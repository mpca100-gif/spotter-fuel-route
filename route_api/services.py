"""Core logic for the Spotter fuel-route assessment.

External calls per request: at most 3
  1-2. Nominatim geocoding for start / finish (skipped if lat,lng is given)
  3.   One OSRM routing call for the whole route

Fuel stations come from the CSV supplied with the assignment. The CSV has no
coordinates, only city/state, so each station is placed at its city centroid
(from the offline `zipcodes` dataset, ~92% of rows match) and projected onto
the route polyline. Stations more than CORRIDOR_MILES from the route are
ignored. That keeps the request fast: no per-station API calls.
"""
import csv
import math
import os
from functools import lru_cache

import requests

RANGE_MILES = 500.0          # maximum vehicle range, per assignment
MPG = 10.0                   # miles per gallon, per assignment
TANK_GALLONS = RANGE_MILES / MPG
CORRIDOR_MILES = 25.0        # how far from the route a station may be
CSV_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "fuel-prices-for-be-assessment.csv")
USER_AGENT = "spotter-fuel-route-assessment/1.0 (Django coding assessment)"


class RouteError(Exception):
    pass


def haversine_miles(lat1, lng1, lat2, lng2):
    r = 3958.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


@lru_cache(maxsize=1)
def load_stations():
    """Load + deduplicate the CSV once, attach city-centroid coordinates."""
    import zipcodes

    city_coords = {}
    for entry in zipcodes.list_all():
        if entry.get("lat") and entry.get("long"):
            city_coords.setdefault(
                (entry["city"].lower(), entry["state"]),
                (float(entry["lat"]), float(entry["long"])),
            )

    stations, seen = [], set()
    with open(CSV_PATH, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            key = (row["OPIS Truckstop ID"], row["Truckstop Name"].strip().lower())
            if key in seen:
                continue
            seen.add(key)
            coords = city_coords.get((row["City"].strip().lower(), row["State"].strip()))
            if not coords:
                continue
            try:
                price = float(row["Retail Price"])
            except (TypeError, ValueError):
                continue
            stations.append({
                "name": row["Truckstop Name"].strip().title(),
                "city": row["City"].strip(),
                "state": row["State"].strip(),
                "address": row["Address"].strip(),
                "price": price,
                "lat": coords[0],
                "lng": coords[1],
            })
    return stations


def geocode(place):
    """Accept 'lat,lng' directly, otherwise one Nominatim call."""
    parts = [p.strip() for p in str(place).split(",")]
    if len(parts) == 2:
        try:
            return float(parts[0]), float(parts[1]), 0
        except ValueError:
            pass
    resp = requests.get(
        "https://nominatim.openstreetmap.org/search",
        params={"q": place, "format": "json", "limit": 1, "countrycodes": "us"},
        headers={"User-Agent": USER_AGENT}, timeout=15,
    )
    resp.raise_for_status()
    hits = resp.json()
    if not hits:
        raise RouteError(f"Could not find location in the USA: {place!r}")
    return float(hits[0]["lat"]), float(hits[0]["lon"]), 1


def fetch_route(start, finish):
    """Exactly one OSRM call. Returns (geometry [[lng,lat],...], miles, seconds)."""
    url = (f"https://router.project-osrm.org/route/v1/driving/"
           f"{start[1]},{start[0]};{finish[1]},{finish[0]}")
    resp = requests.get(url, params={"overview": "full", "geometries": "geojson"},
                        headers={"User-Agent": USER_AGENT}, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    if data.get("code") != "Ok" or not data.get("routes"):
        raise RouteError("No driving route found between those locations.")
    route = data["routes"][0]
    return route["geometry"]["coordinates"], route["distance"] / 1609.344, route["duration"]


def stations_along_route(geometry, total_miles):
    """Project stations onto the route; keep those inside the corridor.

    Route points are sampled roughly every 2 miles before projecting, and
    stations are bounding-box filtered first, so this stays fast.
    """
    points, cumulative, last = [], [], 0.0
    prev = None
    for lng, lat in geometry:
        if prev is not None:
            last += haversine_miles(prev[0], prev[1], lat, lng)
        if not points or last - cumulative[-1] >= 2.0:
            points.append((lat, lng))
            cumulative.append(last)
        prev = (lat, lng)
    if points[-1] != (geometry[-1][1], geometry[-1][0]):
        points.append((geometry[-1][1], geometry[-1][0]))
        cumulative.append(total_miles)

    lats = [p[0] for p in points]
    lngs = [p[1] for p in points]
    pad = CORRIDOR_MILES / 69.0
    candidates = []
    for st in load_stations():
        if not (min(lats) - pad <= st["lat"] <= max(lats) + pad
                and min(lngs) - pad <= st["lng"] <= max(lngs) + pad):
            continue
        best_i, best_d = None, CORRIDOR_MILES
        for i, (plat, plng) in enumerate(points):
            d = haversine_miles(st["lat"], st["lng"], plat, plng)
            if d < best_d:
                best_i, best_d = i, d
        if best_i is not None:
            candidates.append({**st, "mile_marker": round(cumulative[best_i], 1),
                               "detour_miles": round(best_d, 1)})
    candidates.sort(key=lambda s: (s["mile_marker"], s["price"]))
    return candidates


def plan_fuel_stops(candidates, total_miles):
    """Cheapest-fuel plan: classic look-ahead within the 500-mile range.

    The vehicle starts empty and fills first near the start, then at each
    stop buys only enough to reach a cheaper station inside its range, or
    fills up when the current station is the cheapest reachable one. It
    arrives with (near) an empty tank, so total cost = all fuel bought.
    """
    if total_miles <= RANGE_MILES:
        near_start = [c for c in candidates if c["mile_marker"] <= CORRIDOR_MILES]
        pool = near_start or candidates[:1]
        if not pool:
            raise RouteError("No fuel station found near the start of this route.")
        first = min(pool, key=lambda c: c["price"])
        gallons = total_miles / MPG
        return [{**first, "gallons": round(gallons, 2),
                 "cost": round(gallons * first["price"], 2)}]

    near_start = [c for c in candidates if c["mile_marker"] <= CORRIDOR_MILES]
    if not near_start:
        raise RouteError("No fuel station found near the start of this route.")
    current = min(near_start, key=lambda c: c["price"])
    fuel, stops = 0.0, []

    while True:
        remaining = total_miles - current["mile_marker"]
        reachable = [c for c in candidates
                     if current["mile_marker"] + 1 < c["mile_marker"]
                     <= current["mile_marker"] + RANGE_MILES]
        cheapest_ahead = min((c["price"] for c in reachable), default=current["price"])
        saving = (remaining / MPG) * max(current["price"] - cheapest_ahead, 0)
        if remaining <= RANGE_MILES and saving < 5.0:
            buy = remaining / MPG - fuel
            if buy > 0.01:
                stops.append({**current, "gallons": round(buy, 2),
                              "cost": round(buy * current["price"], 2)})
            break
        if not reachable:
            raise RouteError(
                f"No fuel station within {int(RANGE_MILES)} miles after mile "
                f"{current['mile_marker']} on this route.")
        target = min(reachable, key=lambda c: c["price"])
        if current["price"] <= target["price"]:
            buy = min(TANK_GALLONS, remaining / MPG) - fuel
            nxt = max(reachable, key=lambda c: c["mile_marker"])
        else:
            buy = (target["mile_marker"] - current["mile_marker"]) / MPG - fuel
            nxt = target
        buy = max(buy, 0.0)
        if buy > 0.01:
            stops.append({**current, "gallons": round(buy, 2),
                          "cost": round(buy * current["price"], 2)})
            fuel += buy
        fuel -= (nxt["mile_marker"] - current["mile_marker"]) / MPG
        current = nxt
    return stops


def plan_route(start_place, finish_place):
    start_lat, start_lng, calls1 = geocode(start_place)
    finish_lat, finish_lng, calls2 = geocode(finish_place)
    geometry, total_miles, duration_s = fetch_route(
        (start_lat, start_lng), (finish_lat, finish_lng))
    candidates = stations_along_route(geometry, total_miles)
    stops = plan_fuel_stops(candidates, total_miles)
    return {
        "start": {"input": start_place, "lat": start_lat, "lng": start_lng},
        "finish": {"input": finish_place, "lat": finish_lat, "lng": finish_lng},
        "distance_miles": round(total_miles, 1),
        "duration_hours": round(duration_s / 3600, 2),
        "vehicle": {"range_miles": RANGE_MILES, "mpg": MPG},
        "total_gallons": round(sum(s["gallons"] for s in stops), 2),
        "total_fuel_cost": round(sum(s["cost"] for s in stops), 2),
        "fuel_stops": stops,
        "route_geojson": {"type": "LineString",
                          "coordinates": geometry[::max(1, len(geometry) // 500)]},
        "map_url": (f"https://www.openstreetmap.org/directions?engine=fossgis_osrm_car"
                    f"&route={start_lat}%2C{start_lng}%3B{finish_lat}%2C{finish_lng}"),
        "external_api_calls": calls1 + calls2 + 1,
    }
