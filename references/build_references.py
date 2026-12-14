"""Build the public reference values for the live cases from OpenStreetMap.

Places come from Nominatim (OpenStreetMap search). Road distances come from the public OSRM demo
server, which routes on OpenStreetMap roads. No map provider under test is called here.

Writes cases/references.json. Run it again to refresh the references:

  python references/build_references.py

OpenStreetMap data is (c) OpenStreetMap contributors, ODbL 1.0 (https://www.openstreetmap.org/copyright).
"""

import json
import pathlib
import time
import urllib.parse
import urllib.request

OUT = pathlib.Path(__file__).resolve().parents[1] / 'cases' / 'references.json'
USER_AGENT = 'maps-mcp-agent-eval/0.1 (benchmark reference builder)'
METERS_PER_MILE = 1609.344

# Reference id -> Nominatim query. Each result was checked by hand against the OSM map.
PLACES = {
  'la_city_hall': 'Los Angeles City Hall',
  'union_station': 'Union Station, Los Angeles',
  'griffith_observatory': 'Griffith Observatory',
  'santa_monica_pier': 'Santa Monica Pier',
  'crypto_arena': 'Crypto.com Arena',
  'pasadena_city_hall': 'Pasadena City Hall',
  'long_beach_city_hall': 'Long Beach City Hall',
  'dodger_stadium': 'Dodger Stadium',
  'hollywood_bowl': 'Hollywood Bowl',
  'lax': 'Los Angeles International Airport',
}

# Route id -> (ordered place ids, OSRM exclude class or None). The public demo server rejects exclude
# flags, so every route here is the plain fastest route on OSM roads.
ROUTES = {
  'union_station__santa_monica_pier': (['union_station', 'santa_monica_pier'], None),
  'griffith_observatory__crypto_arena': (['griffith_observatory', 'crypto_arena'], None),
  'pasadena_city_hall__long_beach_city_hall': (['pasadena_city_hall', 'long_beach_city_hall'], None),
  'union_station__crypto_arena__santa_monica_pier': (
    ['union_station', 'crypto_arena', 'santa_monica_pier'],
    None,
  ),
  'hollywood_bowl__union_station': (['hollywood_bowl', 'union_station'], None),
}


def get_json(url):
  request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
  with urllib.request.urlopen(request, timeout=60) as response:
    return json.load(response)


def place(query):
  url = 'https://nominatim.openstreetmap.org/search?' + urllib.parse.urlencode(
    {'q': query, 'format': 'json', 'limit': 1}
  )
  hit = get_json(url)[0]
  time.sleep(1.1)  # Nominatim usage policy: at most one request per second
  return {
    'query': query,
    'lat': round(float(hit['lat']), 6),
    'lon': round(float(hit['lon']), 6),
    'osm': f'{hit["osm_type"]}/{hit["osm_id"]}',
    'name': hit['display_name'],
  }


def route(points, exclude):
  coords = ';'.join(f'{p["lon"]},{p["lat"]}' for p in points)
  url = f'https://router.project-osrm.org/route/v1/driving/{coords}?overview=false'
  if exclude:
    url += f'&exclude={exclude}'
  data = get_json(url)
  time.sleep(1.1)
  meters = data['routes'][0]['distance']
  return round(meters / METERS_PER_MILE, 2)


def main():
  places = {key: place(query) for key, query in PLACES.items()}
  routes = {}
  for key, (stops, exclude) in ROUTES.items():
    routes[key] = {
      'stops': stops,
      'exclude': exclude,
      'distance_miles': route([places[s] for s in stops], exclude),
    }
  OUT.write_text(
    json.dumps(
      {
        'built': time.strftime('%Y-%m-%d'),
        'source': 'OpenStreetMap via Nominatim (places) and the OSRM demo server (road distances). '
        'Data (c) OpenStreetMap contributors, ODbL 1.0.',
        'places': places,
        'routes': routes,
      },
      indent=2,
    )
    + '\n'
  )
  print(OUT.read_text())


if __name__ == '__main__':
  main()
