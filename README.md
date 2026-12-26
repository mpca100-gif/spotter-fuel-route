# Spotter Fuel-Route API (Django)

Backend Django Engineer coding assessment for Spotter.

## What it does
`POST /api/route/` takes a start and finish location in the USA and returns:
- the driving route as GeoJSON (for drawing on a map) plus an OpenStreetMap link
- the optimal (cost-effective) fuel stops along the route
- total gallons and total money spent on fuel

Vehicle assumptions from the assignment: **500-mile maximum range, 10 mpg**
(so a 50-gallon tank). The vehicle starts empty, fills first near the start,
and arrives with a near-empty tank, so the total cost is all fuel bought.

## Example
```bash
curl -X POST http://127.0.0.1:8000/api/route/ \
  -H "Content-Type: application/json" \
  -d '{"start": "Chicago, IL", "finish": "Dallas, TX"}'
```
Verified live result: 967.2 miles, 3 fuel stops
(Addison IL $3.079 → Steele MO $2.976 → Caddo Mills TX $2.801),
96.72 gallons, **$291.73 total**, 3 external API calls.
Inputs may also be `"lat,lng"` strings, which skips geocoding (1 call total).

## How it works
1. **Geocoding** — Nominatim (OpenStreetMap), one call each for start/finish,
   skipped entirely when coordinates are passed.
2. **Routing** — exactly **one** OSRM call returns the full route geometry,
   distance and duration. Total external calls per request: 1–3.
3. **Stations** — the supplied `fuel-prices-for-be-assessment.csv` has no
   coordinates, only city/state. Each station is placed at its city centroid
   using the offline `zipcodes` dataset (6,850 stations after de-duplication),
   then projected onto the route. Only stations within 25 miles of the route
   are considered. Route points are sampled ~every 2 miles and stations are
   bounding-box filtered first, so projection is fast with zero extra API calls.
4. **Optimal fuel plan** — look-ahead within the 500-mile range: at each stop,
   buy only enough to reach a cheaper station inside the range; fill up when
   the current station is the cheapest reachable one. If no station exists
   within range, the API returns a clear 422 instead of a wrong plan.

Known approximation: station position is the city centroid, not the exact
truck-stop address, because the CSV contains no coordinates. The response
includes each stop's `detour_miles` and `mile_marker` so this is transparent.

## Run locally
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python manage.py runserver
python manage.py test tests   # 7 tests
```

## Stack
Latest stable Django (verified on 6.1.4), requests, zipcodes.
Free APIs: Nominatim + OSRM (OpenStreetMap data), no API key needed.
