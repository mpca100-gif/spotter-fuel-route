import os
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django
django.setup()

from django.test import Client, SimpleTestCase
from route_api.services import RouteError, haversine_miles, plan_fuel_stops


def station(mile, price, name="Stop"):
    return {"name": name, "city": "X", "state": "TX", "address": "",
            "price": price, "lat": 0.0, "lng": 0.0,
            "mile_marker": float(mile), "detour_miles": 1.0}


class FuelPlanTests(SimpleTestCase):
    def test_short_trip_one_fill_at_cheapest_near_start(self):
        stops = plan_fuel_stops([station(0, 4.0), station(10, 3.0)], 300)
        self.assertEqual(len(stops), 1)
        self.assertEqual(stops[0]["price"], 3.0)
        self.assertAlmostEqual(stops[0]["gallons"], 30.0)
        self.assertAlmostEqual(stops[0]["cost"], 90.0)

    def test_long_trip_never_exceeds_range_and_buys_cheap(self):
        candidates = [station(0, 4.0), station(400, 3.0),
                      station(800, 3.5), station(1200, 3.2)]
        stops = plan_fuel_stops(candidates, 1500)
        miles = [s["mile_marker"] for s in stops]
        self.assertEqual(miles, sorted(miles))
        self.assertAlmostEqual(sum(s["gallons"] for s in stops), 150.0, delta=0.1)
        # First fill only enough to reach the cheaper $3.00 station.
        self.assertAlmostEqual(stops[0]["gallons"], 40.0, delta=0.1)
        self.assertEqual(stops[1]["price"], 3.0)

    def test_gap_over_range_raises(self):
        with self.assertRaises(RouteError):
            plan_fuel_stops([station(0, 3.0), station(900, 3.0)], 1500)

    def test_haversine_chicago_dallas_roughly_800_miles(self):
        d = haversine_miles(41.878, -87.630, 32.777, -96.797)
        self.assertTrue(750 < d < 850)


class ApiTests(SimpleTestCase):
    def test_health(self):
        self.assertEqual(Client().get("/api/health/").status_code, 200)

    def test_route_validation(self):
        resp = Client().post("/api/route/", data="{}", content_type="application/json")
        self.assertEqual(resp.status_code, 400)

    @patch("route_api.views.plan_route", return_value={"total_fuel_cost": 123.45})
    def test_route_ok(self, _mock):
        resp = Client().post("/api/route/",
                             data='{"start": "Chicago, IL", "finish": "Dallas, TX"}',
                             content_type="application/json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["total_fuel_cost"], 123.45)
