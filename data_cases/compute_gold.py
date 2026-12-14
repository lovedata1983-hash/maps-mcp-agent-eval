"""Compute the gold answers for the data cases from your own copy of the free samples on Databricks.

No gold values ship with this repo. You get the free Traffic Stats and Traffic Volumes samples from
Databricks Marketplace into your workspace, then this script builds two small tables from them and
computes the answer to every data case. The output stays on your machine (gold/ is in .gitignore).

  export DATABRICKS_HOST=https://<your-workspace>.cloud.databricks.com
  export DATABRICKS_TOKEN=<a personal access token>
  export DATABRICKS_WAREHOUSE_ID=<a SQL warehouse id>
  python data_cases/compute_gold.py --build \\
    --stats tomtom_traffic_stats.traffic_stats_batch \\
    --volumes tomtom_traffic_volumes.traffic_volumes \\
    --target workspace.default

--build runs the SQL in data_cases/sql/ first (needed once). Leave it out to reuse the tables.

How a case is resolved: take the segments of the named road whose bearing is within 40 degrees of the
asked direction, then keep those within 150 m of the named cross street (or, with no cross street, the
segments nearest to the hint point). The gold answer is the range over those segments. A case whose road
and cross street do not meet in your data is marked "dropped" with the reason, never guessed.
"""

import argparse
import csv
import json
import os
import pathlib
import re
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
KPH_PER_MPH = 1.609344
NEAR_M = 150
DEG_M = 111000  # meters per degree, close enough for 150 m tests at this latitude
ANGLE = 40


def sql_runner():
  host = os.environ['DATABRICKS_HOST'].rstrip('/')
  headers = {'Authorization': f'Bearer {os.environ["DATABRICKS_TOKEN"]}', 'Content-Type': 'application/json'}
  warehouse = os.environ['DATABRICKS_WAREHOUSE_ID']

  def api(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(host + path, data, headers, method=method)
    try:
      with urllib.request.urlopen(request, timeout=300) as response:
        return json.load(response)
    except urllib.error.HTTPError as error:
      raise RuntimeError(f'{error.code}: {error.read().decode()[:500]}') from error

  def run(statement):
    body = {'statement': statement, 'warehouse_id': warehouse, 'wait_timeout': '0s'}
    result = api('POST', '/api/2.0/sql/statements', body)
    while result['status']['state'] in ('PENDING', 'RUNNING'):
      time.sleep(2)
      result = api('GET', f'/api/2.0/sql/statements/{result["statement_id"]}')
    if result['status']['state'] != 'SUCCEEDED':
      raise RuntimeError(json.dumps(result['status'])[:800])
    return (result.get('result') or {}).get('data_array') or []

  return run


def quote(text):
  return "'" + text.replace("'", "''") + "'"


def name_match(names):
  # Route numbers (I-405, US-101, CA-2) match exactly; street names match anywhere in the data's name,
  # so 'western avenue' matches 'South Western Avenue'.
  parts = []
  for name in names:
    if re.fullmatch(r'(I|US|CA|SR)-\d+', name):
      parts.append(f'street_name = {quote(name)}')
    else:
      parts.append(f'lower(street_name) LIKE {quote("%" + name.lower() + "%")}')
  return '(' + ' OR '.join(parts) + ')'


def near_hint(lon, lat, meters):
  return (
    f'st_distancesphere(st_point({lon}, {lat}), '
    f'st_closestpoint(st_geomfromwkt(geometry_wkt), st_point({lon}, {lat}))) < {meters}'
  )


def segments(run, seg, at):
  """Segment ids of the named road, in the asked direction, at the named place. Nearest first."""
  lon, lat = at['hint']
  angle = f'least(abs(bearing_deg - {at["heading"]}) % 360, 360 - abs(bearing_deg - {at["heading"]}) % 360)'
  road = f"""SELECT dseg_id, street_name, geometry_wkt FROM {seg}
    WHERE {name_match(at['road'])} AND {angle} <= {ANGLE} AND {near_hint(lon, lat, 2000)}"""
  if at.get('cross'):
    rows = run(f"""WITH c AS ({road}),
      x AS (SELECT geometry_wkt FROM {seg} WHERE {name_match(at['cross'])} AND {near_hint(lon, lat, 2000)})
      SELECT c.dseg_id, c.street_name,
             min(st_distance(st_geomfromwkt(c.geometry_wkt), st_geomfromwkt(x.geometry_wkt))) * {DEG_M} AS d
      FROM c CROSS JOIN x GROUP BY c.dseg_id, c.street_name HAVING d < {NEAR_M} ORDER BY d""")
    why = f'no {at["direction"]} segment of {at["road"][0]} within {NEAR_M} m of {at["cross"][0]}'
  else:
    rows = run(f"""WITH c AS (SELECT *, st_distancesphere(st_point({lon}, {lat}),
        st_closestpoint(st_geomfromwkt(geometry_wkt), st_point({lon}, {lat}))) AS d FROM ({road}))
      SELECT dseg_id, street_name, d FROM c WHERE d <= (SELECT min(d) FROM c) + {NEAR_M} ORDER BY d""")
    why = f'no {at["direction"]} segment of {at["road"][0]} within 2 km of the hint point'
  if not rows:
    raise LookupError(why)
  return [r[0] for r in rows], sorted({r[1] for r in rows})


def hour_values(run, hours, ids, day, hour):
  rows = run(f"""SELECT median_kph, vehicles_hour, aadt FROM {hours}
    WHERE dseg_id IN ({', '.join(ids)}) AND day_type = {quote(day)} AND hour_local = {int(hour)}
      AND median_kph IS NOT NULL""")
  if not rows:
    raise LookupError(f'no {day} values at hour {hour} for these segments')
  return rows


def mph_range(run, hours, ids, day, hour):
  rows = hour_values(run, hours, ids, day, hour)
  speeds = [float(r[0]) / KPH_PER_MPH for r in rows]
  return round(min(speeds), 1), round(max(speeds), 1)


def gold_row(run, seg, hours, case):
  g = case['gold']
  row = {'id': case['id'], 'kind': case['kind'], 'gold_type': g['type'], 'status': 'ok'}
  try:
    if g['type'] in ('speed', 'speed_kmh'):
      ids, names = segments(run, seg, g['at'])
      lo, hi = mph_range(run, hours, ids, g['day'], g['hour'])
      factor = KPH_PER_MPH if g['type'] == 'speed_kmh' else 1
      row.update(unit='km/h' if factor > 1 else 'mph', lo_a=round(lo * factor, 1), hi_a=round(hi * factor, 1))
      row['note'] = f'{len(ids)} segments named {", ".join(names)}'
    elif g['type'] == 'speed_limit':
      ids, names = segments(run, seg, g['at'])
      rows = run(f'SELECT speed_limit_kph FROM {seg} WHERE dseg_id IN ({", ".join(ids)})')
      limits = [round(float(r[0]) / KPH_PER_MPH) for r in rows]
      row.update(unit='mph', lo_a=min(limits), hi_a=max(limits), note=f'{len(ids)} segments')
    elif g['type'] in ('vehicles_per_day', 'vehicles_in_hour'):
      ids, names = segments(run, seg, g['at'])
      if g['type'] == 'vehicles_per_day':
        rows = run(f'SELECT DISTINCT aadt FROM {hours} WHERE dseg_id IN ({", ".join(ids)}) AND aadt IS NOT NULL')
        unit = 'vehicles per day'
      else:
        rows = [[r[1]] for r in hour_values(run, hours, ids, g['day'], g['hour']) if r[1] is not None]
        unit = 'vehicles in the hour'
      if not rows:
        raise LookupError('no modeled volume for these segments')
      values = [float(r[0]) for r in rows]
      row.update(unit=unit, lo_a=round(min(values)), hi_a=round(max(values)), note=f'{len(ids)} segments; modeled')
    elif g['type'] == 'compare_directions':
      sides = []
      for at in g['at']:
        ids, _ = segments(run, seg, at)
        sides.append((at['direction'], *mph_range(run, hours, ids, g['day'], g['hour'])))
      (la, loa, hia), (lb, lob, hib) = sides
      row.update(unit='mph', label_a=la, lo_a=loa, hi_a=hia, label_b=lb, lo_b=lob, hi_b=hib)
      row['slower'] = la if (loa + hia) < (lob + hib) else lb
      if hia >= lob and hib >= loa:
        row['note'] = 'the two ranges overlap: the slower side is not clear'
    elif g['type'] == 'compare_hours':
      ids, _ = segments(run, seg, g['at'])
      labels = []
      for h in g['hours']:
        labels.append((f'{h % 12 or 12} {"am" if h < 12 else "pm"}', *mph_range(run, hours, ids, g['day'], h)))
      (la, loa, hia), (lb, lob, hib) = labels
      row.update(unit='mph', label_a=la, lo_a=loa, hi_a=hia, label_b=lb, lo_b=lob, hi_b=hib)
      row['slower'] = la if (loa + hia) < (lob + hib) else lb
    else:
      row.update(note='no value: scored as a refusal')
  except LookupError as error:
    row.update(status='dropped', note=str(error))
  return row


def main():
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument('--stats', default='tomtom_traffic_stats.traffic_stats_batch')
  parser.add_argument('--volumes', default='tomtom_traffic_volumes.traffic_volumes')
  parser.add_argument('--target', default='workspace.default', help='catalog.schema you can write to')
  parser.add_argument('--monday', default='2025-09-08', help='first day of the week to read')
  parser.add_argument('--build', action='store_true', help='build the tables from the samples first')
  parser.add_argument('--cases', default=str(ROOT / 'cases' / 'data_cases.json'))
  parser.add_argument('--out', default=str(ROOT / 'gold' / 'data_gold.csv'))
  args = parser.parse_args()

  run = sql_runner()
  if args.build:
    params = {'stats': args.stats, 'volumes': args.volumes, 'target': args.target, 'monday': args.monday}
    for path in sorted((ROOT / 'data_cases' / 'sql').glob('*.sql')):
      print(f'building: {path.name}')
      run(path.read_text().format(**params))
  seg, hours = f'{args.target}.mmae_road_segments', f'{args.target}.mmae_road_hours'

  cases = json.loads(pathlib.Path(args.cases).read_text())['cases']
  rows = []
  for case in cases:
    rows.append(gold_row(run, seg, hours, case))
    print(f'{case["id"]}: {rows[-1]["status"]} {rows[-1].get("note", "")}')
  fields = ['id', 'kind', 'gold_type', 'unit', 'label_a', 'lo_a', 'hi_a', 'label_b', 'lo_b', 'hi_b', 'slower']
  fields += ['status', 'note']
  out = pathlib.Path(args.out)
  out.parent.mkdir(parents=True, exist_ok=True)
  with open(out, 'w', newline='') as f:
    writer = csv.DictWriter(f, fieldnames=fields, lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
  meta = {'monday': args.monday, 'stats': args.stats, 'volumes': args.volumes, 'built': time.strftime('%Y-%m-%d')}
  out.with_suffix('.json').write_text(json.dumps(meta, indent=2) + '\n')
  print(
    f'wrote {out} ({sum(r["status"] == "ok" for r in rows)} ok, {sum(r["status"] == "dropped" for r in rows)} dropped)'
  )


if __name__ == '__main__':
  main()
