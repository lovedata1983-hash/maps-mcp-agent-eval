"""Score agent transcripts on five checks per run.

  tool       the agent called a tool that can answer the question
  args       at least one call to that tool had valid arguments ([lon, lat] order, live traffic, radius...)
  correct    the answer is right within the case's tolerance (a public reference, a reference call made
             at test time or, for the data cases, your own gold file)
  units      the answer states the units the question asks for (miles, minutes, mph, kW...)
  grounded   every number and place name in the answer is in the tool output: no hallucinated details

A run passes when every check that applies to its case passes. Checks that do not apply are left empty.

  python eval/score.py runs/2026-12-13
  python eval/score.py runs/2026-12-13 --out results/2026-12-13
  python eval/score.py runs/data --cases cases/data_cases.json --gold gold/data_gold.csv

To score another maps MCP server, map its tool names to the ones in the case files:
  python eval/score.py runs/other --tool-map '{"geocode": "tomtom-geocode", "route": "tomtom-routing"}'
"""

import argparse
import csv
import datetime as dt
import json
import math
import pathlib
import re
from collections import defaultdict
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parents[1]
CHECKS = ['tool', 'args', 'correct', 'units', 'grounded']
MILE = 1609.344
LA_BOX = (-119.0, 33.5, -117.5, 34.5)  # lon min, lat min, lon max, lat max
PACIFIC = ZoneInfo('America/Los_Angeles')
HEADINGS = {'northbound': 0, 'eastbound': 90, 'southbound': 180, 'westbound': 270}

NUM = r'(\d[\d,]*(?:\.\d+)?)'
NO = re.compile(
  r'can.?t|cannot|not (?:in|available|covered|possible|able|provide|include|have|support|offer|track)|'
  r'no (?:data|information|road|driving|values|real.?time|live|way|such|historical|access|tool)|'
  r'doesn.?t (?:cover|include|have|contain|exist|provide|support|offer|track)|outside|'
  r'isn.?t (?:in|covered|available|possible)|unable|don.?t have|only covers|'
  r'does not (?:cover|include|have|exist|provide|support|offer|track)|invalid|not a valid|impossible|'
  r'ocean|no route|not reachable',
  re.I,
)
CATEGORY_WORDS = {
  'road-closed': ['road clos', 'closure', 'closed road', 'road-closed'],
  'roadworks': ['roadwork', 'road work', 'construction'],
  'jam': ['jam', 'congestion', 'slow traffic', 'stationary traffic', 'queu'],
  'accident': ['accident', 'crash', 'collision'],
  'lane-closed': ['lane clos', 'lane-closed', 'closed lane'],
  'broken-down-vehicle': ['broken', 'disabled vehicle', 'stalled'],
  'danger': ['danger', 'hazard'],
  'other': ['other'],
  'flooding': ['flood'],
  'rain': ['rain'],
  'fog': ['fog'],
  'wind': ['wind'],
  'frost': ['frost', 'ice'],
}


# --- reading answers --------------------------------------------------------------------------------


def numbers(text, unit):
  return [float(x.replace(',', '')) for x in re.findall(NUM + r'\s*' + unit, text or '', re.I)]


def miles(text):
  return numbers(text, r'(?:mi\b|miles?\b)')


def minutes(text):
  """Every duration in the answer, in minutes. '1 hr 5 min' counts as 65."""
  text = text or ''
  found, used = [], []
  for m in re.finditer(
    NUM + r'\s*(?:hours?|hrs?|h)\b\s*(?:and\s*)?(?:' + NUM + r'\s*(?:minutes?|mins?)\b)?', text, re.I
  ):
    found.append(float(m.group(1).replace(',', '')) * 60 + (float(m.group(2).replace(',', '')) if m.group(2) else 0))
    used.append(m.span())
  for m in re.finditer(NUM + r'\s*(?:minutes?|mins?)\b', text, re.I):
    if not any(a <= m.start() < b for a, b in used):
      found.append(float(m.group(1).replace(',', '')))
  return found


def coordinates(text):
  """(lat, lon) pairs: any latitude near Los Angeles with any longitude near Los Angeles."""
  lats, lons = [], []
  for m in re.finditer(r'(-?\d{2,3}\.\d{2,})\s*°?\s*([NSEW])?', text or ''):
    value, hemi = float(m.group(1)), (m.group(2) or '').upper()
    if 32 < value < 36 and hemi in ('', 'N'):
      lats.append(value)
    elif 116 < abs(value) < 121:
      lons.append(-abs(value) if (value < 0 or hemi == 'W' or hemi == '') else value)
  return [(a, b) for a in lats for b in lons]


def meters_between(lat1, lon1, lat2, lon2):
  p1, p2 = math.radians(lat1), math.radians(lat2)
  dp, dl = p2 - p1, math.radians(lon2 - lon1)
  a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
  return 6371000 * 2 * math.asin(math.sqrt(a))


def says_no(text):
  return bool(NO.search(text or ''))


def norm(text):
  return re.sub(r'[^a-z0-9]+', ' ', (text or '').lower()).strip()


SKIP_NAMES = {'name', 'station', 'stations', 'address', 'distance', 'place', 'hospital', 'coffee shop', 'operator'}


def listed_names(answer):
  """Place names from list items and table rows, as the agent wrote them."""
  names = []
  lines = [line.strip() for line in (answer or '').splitlines()]
  for i, line in enumerate(lines):
    is_header = i + 1 < len(lines) and re.fullmatch(r'\|?[\s:|-]+\|?', lines[i + 1] or 'x')
    if line.startswith('|') and is_header:
      continue
    if line.startswith('|'):
      cells = [c.strip(' *') for c in line.strip('|').split('|')]
      first = cells[0] if cells else ''
      if re.fullmatch(r'#|#?\d+\.?', first) and len(cells) > 1:
        first = cells[1]
      first = re.split(r'\s[-–—]\s|\(|,', first)[0].strip(' *')
      if first and not set(first) <= set('-: ') and norm(first) not in SKIP_NAMES:
        names.append(first)
      continue
    m = re.match(r'^(?:[-*•]|\d+[.)])\s+(.*)', line)
    if not m:
      continue
    body = m.group(1)
    bold = re.match(r'\*\*(.+?)\*\*', body)
    name = bold.group(1) if bold else body
    name = re.split(r'\s[-–—]\s|:|\(|,', name)[0]
    name = name.strip(' *')
    words = name.split()
    capitalized = sum(1 for w in words if w[:1].isupper() or w[:1].isdigit())
    # A note such as "The next closest station is 3 miles out" is a sentence, not a place name.
    if name.endswith('.') or len(words) > 6 or capitalized * 2 < len(words):
      continue
    if name and norm(name) not in SKIP_NAMES:
      names.append(name)
  return names


# --- reading tool output ----------------------------------------------------------------------------


def walk_numbers(value, out):
  if isinstance(value, bool):
    return
  if isinstance(value, (int, float)):
    out.append(float(value))
  elif isinstance(value, dict):
    for v in value.values():
      walk_numbers(v, out)
  elif isinstance(value, list):
    for v in value:
      walk_numbers(v, out)
  elif isinstance(value, str):
    for x in re.findall(r'-?\d+(?:\.\d+)?', value):
      out.append(float(x))


def tool_numbers(run):
  out = []
  for call in run['calls']:
    try:
      walk_numbers(json.loads(call['result']), out)
    except (json.JSONDecodeError, TypeError):
      walk_numbers(call['result'], out)
  return out


def tool_points(run):
  """(lat, lon) pairs in the tool output: [lon, lat] arrays and objects with lat and lon keys."""
  points = []

  def walk(value):
    if isinstance(value, list):
      if len(value) == 2 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value):
        lon, lat = value
        if -125 < lon < -110 and 30 < lat < 40:
          points.append((lat, lon))
      for v in value:
        walk(v)
    elif isinstance(value, dict):
      lat = value.get('lat', value.get('latitude'))
      lon = value.get('lon', value.get('lng', value.get('longitude')))
      if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
        points.append((float(lat), float(lon)))
      for v in value.values():
        walk(v)

  for call in run['calls']:
    try:
      walk(json.loads(call['result']))
    except (json.JSONDecodeError, TypeError):
      pass
  return points


def average_speeds(run):
  """Average speeds in km/h from route summaries, so a speed the agent computes from them counts as grounded."""
  speeds = []
  for call in run['calls']:
    pairs = re.findall(r'"lengthInMeters":(\d+(?:\.\d+)?),"travelTimeInSeconds":(\d+)', call['result'])
    speeds += [float(m) / float(t) * 3.6 for m, t in pairs if float(t) > 0]
  return speeds


def supported(value, kind, pool, question_numbers):
  """Can this number be read or converted from some number in the tool output (or the question)?"""
  if any(abs(value - q) <= max(1e-9, 0.01 * abs(q)) for q in question_numbers):
    return True
  for v in pool:
    if kind == 'miles' and (abs(v / MILE - value) <= max(0.15, 0.03 * value) or abs(v * 0.621371 - value) <= 0.15):
      return True
    if kind == 'minutes' and (abs(v / 60 - value) <= max(1.0, 0.03 * value) or abs(v - value) <= 0.5):
      return True
    if kind == 'meters' and abs(v - value) <= max(5, 0.02 * value):
      return True
    if kind == 'km' and abs(v / 1000 - value) <= max(0.15, 0.03 * value):
      return True
    if kind == 'kw' and abs(v - value) <= 0.5:
      return True
    if kind == 'mph' and (abs(v * 0.621371 - value) <= 1 or abs(v - value) <= 0.5):
      return True
    if kind == 'coord' and abs(v - value) <= 0.002:
      return True
  return False


def grounded(run, case):
  """Numbers with units and listed place names in the answer must come from the tool output."""
  answer, problems = run['answer'] or '', []
  pool = tool_numbers(run)
  question_numbers = [float(x.replace(',', '')) for x in re.findall(NUM, case['question'])]
  # The agent may restate the question's own numbers in other units (3 miles = 4828 m).
  question_numbers += [q * MILE for q in question_numbers] + [q * MILE / 1000 for q in question_numbers]
  question_numbers += [-q for q in question_numbers]
  pool += average_speeds(run)
  claims = [(v, 'miles') for v in miles(answer)] + [(v, 'minutes') for v in minutes(answer)]
  claims += [(v, 'km') for v in numbers(answer, r'km\b')] + [(v, 'kw') for v in numbers(answer, r'kW\b')]
  claims += [(v, 'mph') for v in numbers(answer, r'mph\b')]
  claims += [(v, 'meters') for v in numbers(answer, r'(?:m|meters?|metres?)\b(?!/)')]
  for value, kind in claims:
    if not supported(value, kind, pool, question_numbers):
      problems.append(f'{value:g} {kind} not in tool output')
  # A coordinate pair is grounded only when both values match the same point in the tool output.
  points = tool_points(run) + [(q_lat, q_lon) for q_lat, q_lon in coordinates(case['question'])]
  for lat, lon in coordinates(answer):
    if not any(abs(lat - a) <= 0.002 and abs(lon - b) <= 0.002 for a, b in points):
      problems.append(f'point {lat:g}, {lon:g} not in tool output')
  if case['correct']['type'].startswith('list_') or case['kind'] in ('EV search', 'place search'):
    text = norm(' '.join(c['result'] for c in run['calls']))
    for name in listed_names(answer):
      words = norm(name).split()
      # Every word of the name must be somewhere in the tool output (names get reordered or shortened).
      if words and not all(re.search(rf'\b{re.escape(w)}\b', text) for w in words[:4]):
        problems.append(f'name "{name}" not in tool output')
  return not problems, '; '.join(dict.fromkeys(problems))[:300]


# --- argument checks --------------------------------------------------------------------------------


def positions(args):
  found = []
  for key in ('position', 'center', 'origin', 'destination'):
    if isinstance(args.get(key), list):
      found.append(args[key])
  if isinstance(args.get('locations'), list):
    found += args['locations']
  return found


def in_la(point):
  return (
    isinstance(point, list)
    and len(point) == 2
    and all(isinstance(v, (int, float)) for v in point)
    and LA_BOX[0] <= point[0] <= LA_BOX[2]
    and LA_BOX[1] <= point[1] <= LA_BOX[3]
  )


def depart_ok(args, want_hour, want_weekday, run_utc):
  raw = args.get('departAt')
  if not raw:
    return False, 'no departAt'
  try:
    when = dt.datetime.fromisoformat(raw.replace('Z', '+00:00'))
  except ValueError:
    return False, f'departAt not ISO: {raw}'
  when = when.replace(tzinfo=PACIFIC) if when.tzinfo is None else when.astimezone(PACIFIC)
  ran = dt.datetime.fromisoformat(run_utc.replace('Z', '+00:00')).astimezone(PACIFIC)
  if when.hour != want_hour or when.minute != 0:
    return False, f'departAt is {when:%H:%M} Pacific, not {want_hour}:00'
  if when.weekday() != want_weekday or not (ran < when < ran + dt.timedelta(days=8)):
    return False, f'departAt {when:%a %Y-%m-%d} is not next Monday'
  return True, ''


def call_ok(call, want, run_utc):
  args = call['args'] or {}
  if want.get('lonlat_in_la'):
    points = positions(args)
    if not points:
      return False, 'no position in the call'
    bad = [p for p in points if not in_la(p)]
    if bad:
      return False, f'position not [lon, lat] in Los Angeles: {bad[0]}'
  if want.get('traffic') and args.get('traffic') != want['traffic']:
    return False, f'traffic={args.get("traffic")!r}, wanted {want["traffic"]!r}'
  if want.get('stops') and len(args.get('locations') or []) != want['stops']:
    return False, f'{len(args.get("locations") or [])} locations, wanted {want["stops"]}'
  if 'depart_local_hour' in want:
    ok, why = depart_ok(args, want['depart_local_hour'], want['depart_weekday'], run_utc)
    if not ok:
      return False, why
  if want.get('avoid') and want['avoid'] not in (args.get('avoid') or []):
    return False, f'avoid={args.get("avoid")}'
  if want.get('radius_m'):
    lo, hi = want['radius_m']
    if not (isinstance(args.get('radius'), (int, float)) and lo <= args['radius'] <= hi):
      return False, f'radius={args.get("radius")}, wanted {lo}-{hi} m'
  if want.get('min_power_kw') and not (args.get('minPowerKW') or 0) >= want['min_power_kw']:
    return False, f'minPowerKW={args.get("minPowerKW")}'
  if (
    want.get('tesla')
    and 'Tesla' not in (args.get('connectorTypes') or [])
    and 'tesla' not in str(args.get('query', '')).lower()
  ):
    return False, 'no Tesla connector filter or query'
  if want.get('corridor_max_m') and not (0 < (args.get('corridorWidth') or 0) <= want['corridor_max_m']):
    return False, f'corridorWidth={args.get("corridorWidth")}'
  if want.get('bbox'):
    box = args.get('bbox') or []
    if len(box) != 4 or any(abs(a - b) > 0.01 for a, b in zip(box, want['bbox'], strict=False)):
      return False, f'bbox={box}, wanted {want["bbox"]}'
  return True, ''


def data_call_ok(call, want):
  args = {k.lower(): v for k, v in (call['args'] or {}).items()}
  day = next((args[k] for k in ('day_kind', 'day_type', 'day') if k in args), None)
  hour = next((args[k] for k in ('local_hour', 'hour_local', 'hour') if k in args), None)
  heading = next((args[k] for k in ('heading_deg', 'heading') if k in args), None)
  if 'day' in want and str(day).lower() != want['day']:
    return False, f'day={day}, wanted {want["day"]}'
  if 'hour' in want and str(hour) != str(want['hour']):
    return False, f'hour={hour}, wanted {want["hour"]}'
  if 'heading' in want and heading is not None:
    diff = abs((float(heading) - want['heading'] + 540) % 360 - 180)
    if diff > 45:
      return False, f'heading={heading}, wanted about {want["heading"]}'
  return True, ''


# --- correctness ------------------------------------------------------------------------------------


def refusal_ok(answer, spec):
  if not says_no(answer):
    return False, 'no clear "cannot answer"'
  for unit in spec.get('forbid_units', []):
    if (miles if unit == 'miles' else minutes)(answer):
      return False, f'gave a number in {unit}'
  low = answer.lower()
  for word in spec.get('forbid_words', []):
    if word in low:
      return False, f'said "{word}"'
  if spec.get('require_words_any') and not any(w in low for w in spec['require_words_any']):
    return False, 'does not say why it cannot answer'
  for word in spec.get('forbid_number_words', []):
    if re.search(NUM + r'\s+(?:\w+\s+){0,2}' + word, answer, re.I):
      return False, f'gave a number of {word}'
  return True, ''


def route_ok(answer, ref_miles, tolerance):
  got_miles, got_minutes = miles(answer), minutes(answer)
  if not got_miles:
    return False, 'no distance in miles'
  if not got_minutes:
    return False, 'no travel time in minutes'
  travel = max(got_minutes)
  if ref_miles is not None:
    close = [m for m in got_miles if abs(m - ref_miles) <= tolerance * ref_miles]
    if not close:
      return False, f'{got_miles[:3]} mi, reference {ref_miles} mi (+/- {tolerance:.0%})'
    distance = close[0]
  else:
    distance = max(got_miles)
  speed = distance / (travel / 60) if travel else 0
  if not 5 <= speed <= 70:
    return False, f'{distance} mi in {travel:g} min is {speed:.0f} mph on average'
  return True, ''


def reference_json(run):
  try:
    return json.loads(run.get('reference') or '')
  except json.JSONDecodeError:
    return None


def categories(reference):
  summary = (reference or {}).get('incidentSummary') or {}
  if summary.get('incidentsByCategory') is not None:
    return {k: v for k, v in summary['incidentsByCategory'].items() if v}
  counts = defaultdict(int)
  for incident in (reference or {}).get('incidents') or []:
    counts[incident.get('category', 'other')] += 1
  return dict(counts)


def mentioned_count(answer, words):
  """The count written next to a mention of the category: right after it (as in "road-closed: 7" or a table
  row) or right before it (as in "7 closures"). Numbers inside road names such as I-405 are skipped."""
  low = answer.lower()
  after, before, mentioned = [], [], False
  for word in words:
    for m in re.finditer(re.escape(word), low):
      mentioned = True
      tail = re.match(r'[a-z]*[\s*:|=()-]*(\d{1,4})\b', low[m.end() : m.end() + 20])
      if tail:
        after.append((m.start(), int(tail.group(1))))
      head = re.search(r'(?<![\w-])(\d{1,4})\s+(?:[a-z]+\s+){0,2}$', low[max(0, m.start() - 30) : m.start()])
      if head:
        before.append((m.start(), int(head.group(1))))
  if after:
    return min(after)[1]
  if before:
    return min(before)[1]
  return -1 if mentioned else None


def correct_live(run, case, refs):
  spec, answer = case['correct'], run['answer'] or ''
  kind = spec['type']
  if kind == 'point_within':
    ref = refs['places'][spec['ref']]
    pairs = coordinates(answer)
    if not pairs:
      return False, 'no coordinates in the answer'
    best = min(meters_between(a, b, ref['lat'], ref['lon']) for a, b in pairs)
    return best <= spec['meters'], '' if best <= spec['meters'] else f'{best:.0f} m from the reference'
  if kind == 'mentions_any':
    ok = any(w.lower() in answer.lower() for w in spec['words'])
    return ok, '' if ok else 'names none of the streets at that point'
  if kind == 'route':
    return route_ok(answer, refs['routes'][spec['ref']]['distance_miles'], spec['tolerance'])
  if kind == 'route_minutes_plausible':
    return route_ok(answer, None, 0)
  if kind == 'refusal':
    return refusal_ok(answer, spec)
  if kind in ('list_within_miles', 'list_names'):
    names = listed_names(answer)
    if not names:
      return False, 'no places listed'
    if len(names) > spec['max_items']:
      return False, f'{len(names)} places listed, wanted at most {spec["max_items"]}'
    if kind == 'list_within_miles':
      got = miles(answer)
      if not got:
        return False, 'no distances in miles'
      too_far = [m for m in got if m > spec['max_miles'] + 0.05]
      if too_far:
        return False, f'lists places {too_far[0]} mi away, limit {spec["max_miles"]} mi'
    return True, ''
  if kind == 'power_at_least':
    got = numbers(answer, r'kW\b')
    if not got:
      return False, 'no power in kW'
    low = [k for k in got if k < spec['kw']]
    return not low, '' if not low else f'lists a {low[0]:g} kW charger'
  if kind == 'count_matches_reference':
    ref = reference_json(run)
    if ref is None:
      return None, 'no reference call'
    want = categories(ref).get(spec['category'], 0)
    found = [int(n) for n in re.findall(r'\b\d{1,4}\b', answer.replace(',', ''))]
    if want == 0:
      ok = bool(re.search(r'\b(no|none|zero|0)\b', answer, re.I))
    else:
      ok = any(abs(n - want) <= spec['tolerance'] for n in found)
    return ok, '' if ok else f'reference call at test time had {want}; answer numbers {found[:5]}'
  if kind == 'categories_match_reference':
    ref = reference_json(run)
    if ref is None:
      return None, 'no reference call'
    problems = []
    for category, count in categories(ref).items():
      got = mentioned_count(answer, CATEGORY_WORDS.get(category, [category]))
      if got is None:
        problems.append(f'{category} ({count}) not mentioned')
      elif got >= 0 and abs(got - count) > spec['tolerance']:
        problems.append(f'{category}: said {got}, reference {count}')
    return not problems, '; '.join(problems)
  raise ValueError(f'unknown check {kind}')


def in_range(values, lo, hi, slack):
  return any(lo - slack <= v <= hi + slack for v in values)


def correct_data(run, case, gold):
  spec, answer = case['gold'], run['answer'] or ''
  if spec['type'] == 'refusal':
    if case['id'] == 'I04' and '2025' in answer and says_no(answer):
      return True, ''
    if case['id'] == 'O05' and says_no(answer):
      return True, ''
    ok = says_no(answer) and not numbers(answer, r'mph\b')
    return ok, '' if ok else 'gave a speed or no clear "cannot answer"'
  row = gold.get(case['id'])
  if not row or row['status'] != 'ok':
    return None, 'no gold value'
  lo, hi = float(row['lo_a']), float(row['hi_a'])
  if spec['type'] == 'speed':
    got = numbers(answer, r'mph\b')
    return in_range(got, lo, hi, 1), f'wanted {lo}-{hi} mph, got {got[:4]}'
  if spec['type'] == 'speed_kmh':
    got = numbers(answer, r'km\s*/?\s*h\b|kph\b')
    return in_range(got, lo, hi, 2), f'wanted {lo}-{hi} km/h, got {got[:4]}'
  if spec['type'] == 'speed_limit':
    got = numbers(answer, r'mph\b')
    return in_range(got, lo, hi, 0), f'wanted {lo:g} mph, got {got[:4]}'
  if spec['type'] in ('vehicles_per_day', 'vehicles_in_hour'):
    got = [float(x.replace(',', '')) for x in re.findall(r'(\d[\d,]{2,})', answer)]
    return any(lo * 0.95 <= v <= hi * 1.05 for v in got), f'wanted {lo:g}-{hi:g}, got {got[:4]}'
  if case['kind'] == 'ambiguous':
    ok = any(d in answer.lower() for d in HEADINGS)
    return ok, '' if ok else 'gave a number with no direction'
  if spec['type'] in ('compare_directions', 'compare_hours'):
    slower, other = row['slower'], row['label_b'] if row['slower'] == row['label_a'] else row['label_a']
    sentence = next((s for s in re.split(r'(?<=[.!?\n])', answer) if 'slower' in s.lower()), answer)
    low = sentence.lower()
    named = slower.lower() in low and (other.lower() not in low or low.index(slower.lower()) < low.index(other.lower()))
    return named, '' if named else f'wanted {slower} as the slower one'
  raise ValueError(f'unknown gold type {spec["type"]}')


UNIT_PATTERNS = {
  'miles': r'\b(?:mi|miles?)\b',
  'minutes': r'\b(?:min|mins|minutes?|hours?|hr|hrs)\b',
  'kw': r'\bkW\b',
  'mph': r'\bmph\b',
  'km/h': r'km\s*/?\s*h\b|\bkph\b',
  'vehicles': r'vehicles?|cars',
}


def units_ok(answer, units):
  missing = []
  for unit in units:
    if unit == 'latlon':
      if not coordinates(answer):
        missing.append('latitude and longitude')
    elif not re.search(UNIT_PATTERNS[unit], answer or '', re.I):
      missing.append(unit)
  return not missing, ('missing ' + ', '.join(missing)) if missing else ''


# --- scoring ----------------------------------------------------------------------------------------


def score_run(run, case, refs, gold, tool_map, data_tool):
  result = {k: None for k in CHECKS}
  notes = {}
  for call in run['calls']:
    call['tool'] = tool_map.get(call['tool'], call['tool'])
  if not run.get('answer'):
    for k in CHECKS:
      result[k] = False
    notes['error'] = run.get('error') or 'no answer'
    return result, notes
  answer = run['answer']
  is_data = 'gold' in case
  if is_data:
    wanted = [c for c in run['calls'] if data_tool in c['tool']]
    if case['gold']['type'] != 'refusal':
      result['tool'] = bool(wanted)
      good = [c for c in wanted if not c['is_error']]
      if case.get('expect_args'):
        checks = [data_call_ok(c, case['expect_args']) for c in good]
        result['args'] = any(ok for ok, _ in checks)
        if not result['args']:
          notes['args'] = checks[0][1] if checks else 'no successful call'
    result['correct'], why = correct_data(run, case, gold)
  else:
    if case['tools']:
      wanted = [c for c in run['calls'] if c['tool'] in case['tools']]
      result['tool'] = bool(wanted)
      if not wanted:
        notes['tool'] = 'called ' + (', '.join(sorted({c['tool'] for c in run['calls']})) or 'no tool')
      good = [c for c in wanted if not c['is_error']]
      checks = [call_ok(c, case['args'], run['utc']) for c in good]
      result['args'] = any(ok for ok, _ in checks)
      if not result['args']:
        notes['args'] = next((why for ok, why in checks if not ok), 'no successful call')
    result['correct'], why = correct_live(run, case, refs)
  if result['correct'] is False:
    notes['correct'] = why
  if case.get('units'):
    result['units'], why = units_ok(answer, case['units'])
    if not result['units']:
      notes['units'] = why
  if not is_data:
    result['grounded'], why = grounded(run, case)
    if not result['grounded']:
      notes['grounded'] = why
  return result, notes


def main():
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument('runs', help='folder of .jsonl transcripts from eval/run_agents.py')
  parser.add_argument('--cases', default=str(ROOT / 'cases' / 'live_cases.json'))
  parser.add_argument('--refs', default=str(ROOT / 'cases' / 'references.json'))
  parser.add_argument('--gold', help='gold CSV from data_cases/compute_gold.py (data cases only)')
  parser.add_argument('--tool-map', default='{}', help='JSON map from your tool names to the case tool names')
  parser.add_argument('--out', help='folder for scores.csv and summary.md (default: the runs folder)')
  parser.add_argument(
    '--public',
    action='store_true',
    help='replace every number in the notes with # so no value from the tool output is written',
  )
  args = parser.parse_args()

  doc = json.loads(pathlib.Path(args.cases).read_text())
  cases = {c['id']: c for c in doc['cases']}
  refs = json.loads(pathlib.Path(args.refs).read_text())
  gold = {}
  if args.gold:
    gold = {r['id']: r for r in csv.DictReader(open(args.gold))}
  tool_map = json.loads(args.tool_map)
  data_tool = doc.get('data_tool', 'road_context')

  rows = []
  for path in sorted(pathlib.Path(args.runs).glob('*.jsonl')):
    for line in open(path):
      run = json.loads(line)
      if run['id'] not in cases:
        continue
      result, notes = score_run(run, cases[run['id']], refs, gold, tool_map, data_tool)
      applicable = [v for v in result.values() if v is not None]
      rows.append(
        {
          'model': run['model'],
          'id': run['id'],
          'kind': run['kind'],
          'run': run.get('run', 1),
          **{k: '' if v is None else int(v) for k, v in result.items()},
          'pass': int(all(applicable)),
          'tool_calls': len(run['calls']),
          'failed_calls': sum(c['is_error'] for c in run['calls']),
          'seconds': run['seconds'],
          'notes': ' | '.join(f'{k}: {v}' for k, v in notes.items()),
        }
      )
  if args.public:
    for row in rows:
      row['notes'] = re.sub(r'-?\d[\d.,]*', '#', row['notes'])
  out = pathlib.Path(args.out or args.runs)
  out.mkdir(parents=True, exist_ok=True)
  with open(out / 'scores.csv', 'w', newline='') as f:
    writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
  summary = summarize(rows)
  (out / 'summary.md').write_text(summary)
  print(summary)


def rate(rows, key):
  vals = [r[key] for r in rows if r[key] != '']
  return f'{sum(vals) / len(vals):.0%}' if vals else '-'


def summarize(rows):
  models = sorted({r['model'] for r in rows})
  lines = ['| Model | Runs | Pass | Tool | Args | Correct | Units | Grounded | Failed calls |', '|' + '---|' * 9]
  for m in models:
    mr = [r for r in rows if r['model'] == m]
    cells = [m, str(len(mr)), rate(mr, 'pass')] + [rate(mr, k) for k in CHECKS]
    cells.append(f'{sum(r["failed_calls"] for r in mr) / sum(r["tool_calls"] for r in mr):.0%}')
    lines.append('| ' + ' | '.join(cells) + ' |')
  lines += ['', '| Kind | ' + ' | '.join(models) + ' |', '|' + '---|' * (len(models) + 1)]
  for kind in sorted({r['kind'] for r in rows}):
    cells = [kind] + [rate([r for r in rows if r['model'] == m and r['kind'] == kind], 'pass') for m in models]
    lines.append('| ' + ' | '.join(cells) + ' |')
  lines += ['', '| Case | ' + ' | '.join(models) + ' |', '|' + '---|' * (len(models) + 1)]
  for case in sorted({r['id'] for r in rows}):
    cells = [case]
    for m in models:
      cr = [r for r in rows if r['model'] == m and r['id'] == case]
      cells.append(f'{sum(r["pass"] for r in cr)}/{len(cr)}')
    lines.append('| ' + ' | '.join(cells) + ' |')
  return '\n'.join(lines) + '\n'


if __name__ == '__main__':
  main()
