import random
import unittest
from decimal import Decimal as D
from functools import lru_cache
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase

from places import place
from planner import CoverageError, Station, match, plan


def station(mile, price):
    return D(mile), Station(str(mile), "Test station", D(price), 0, 0)


def optimal_reference(miles, prices, initial):
    @lru_cache(None)
    def oracle(i, blocks):
        if i == len(miles) - 1:
            return 0
        gap = miles[i + 1] - miles[i]
        return min(
            (
                10 * buy * prices[i] + oracle(i + 1, blocks + buy - gap)
                for buy in range(6 - blocks)
                if blocks + buy >= gap
            ),
            default=float("inf"),
        )

    return oracle(0, initial)


class FuelTests(unittest.TestCase):
    def test_full_tank_bounds(self):
        self.assertEqual(plan(D(500), [], D(50)), ([], "0.00"))
        with self.assertRaises(CoverageError):
            plan(D(501), [], D(50))

    def test_cost_against_exhaustive_reference(self):
        rng = random.Random(2026)
        for _ in range(70):
            miles = [0, *sorted(rng.sample(range(1, 15), 6)), 15]
            prices = [rng.randint(2, 6) for m in miles]
            initial = rng.randrange(6)

            # Unit of distance is 100 miles. A ten-gallon block drives 100 miles.
            expected = optimal_reference(miles, prices, initial)
            stations = [station(m * 100, p) for m, p in zip(miles[:-1], prices)]
            if expected == float("inf"):
                with self.assertRaises(CoverageError):
                    plan(D(1500), stations, D(initial * 10))
            else:
                self.assertEqual(
                    D(plan(D(1500), stations, D(initial * 10))[1]), expected
                )

    def test_segment_midpoint(self):
        s = Station("1", "A", D(3), -99.5, 35.001)
        matches = match([(-100, 35), (-99, 35)], [16093.44], [s])
        self.assertAlmostEqual(float(matches[0][0]), 5.0)

    def test_us_place(self):
        self.assertAlmostEqual(place("Tulsa, ok")[0], -95.99, places=1)
        with self.assertRaises(ValueError):
            place("Nairobi, KE")


class ApiTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_invalid(self):
        for params in (
            {},
            {"start": "Tulsa, OK", "finish": "Paris, FR"},
            {"start": "a", "finish": "b", "initial_gallons": "NaN"},
        ):
            self.assertEqual(self.client.get("/api/route/", params).status_code, 400)

    @patch("views.driving_route")
    def test_short_trip_cached(self, drive):
        drive.return_value = {
            "geometry": {"coordinates": [[-90, 35], [-89, 35]]},
            "legs": [{"annotation": {"distance": [10000]}}],
        }
        params = {"start": "Tulsa, OK", "finish": "Oklahoma City, OK"}
        for _ in range(2):
            response = self.client.get("/api/route/", params)
            self.assertEqual(response.json()["total_spent_usd"], "0.00")
        self.assertEqual(drive.call_count, 1)

    @patch("views.match")
    @patch("views.driving_route")
    def test_access_road_changes_cost(self, drive, match_stations):
        match_stations.return_value = [station(450, 3)]
        coords = [[-90, 35], [-89, 35]]
        drive.side_effect = [
            {
                "geometry": {"coordinates": coords},
                "legs": [{"annotation": {"distance": [965606.4]}}],
            },
            {
                "geometry": {"coordinates": coords},
                "legs": [{"distance": 730000}, {"distance": 250000}],
            },
        ]
        params = {"start": "Tulsa, OK", "finish": "Oklahoma City, OK"}
        for _ in range(2):
            data = self.client.get("/api/route/", params).json()
            self.assertEqual(data["total_spent_usd"], "32.68")
            self.assertEqual(len(data["fuel_stops"]), 1)
        self.assertEqual(drive.call_count, 2)


class InputTests(SimpleTestCase):
    @patch("views.driving_route")
    def test_post_map_replay_reuses_route(self, drive):
        cache.clear()
        drive.return_value = {
            "geometry": {"coordinates": [[-90, 35], [-89, 35]]},
            "legs": [{"annotation": {"distance": [10000]}}],
        }
        payload = {"start": "35,-90", "finish": "35,-89", "initial_gallons": 7}
        response = self.client.post(
            "/api/route/", payload, content_type="application/json"
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        replay = self.client.get(body["map_url"].replace("/map/", "/api/route/")).json()
        self.assertEqual(body, replay)
        self.assertEqual(drive.call_count, 1)

    def test_foreign_and_invalid_coordinates(self):
        for point in ("43.6532,-79.3832", "25.68,-100.31", "nan,1", "91,181"):
            with self.assertRaises(ValueError):
                place(point)
        for point in ("21.31,-157.86", "61.22,-149.90"):
            self.assertEqual(len(place(point)), 2)

    def test_malformed_post(self):
        for body in ("[]", "null", "{", '{"start":1,"finish":"Tulsa, OK"}'):
            self.assertEqual(
                self.client.post(
                    "/api/route/", body, content_type="application/json"
                ).status_code,
                400,
            )


class FinalAccountingTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    @patch("views.match", return_value=[])
    @patch("views.driving_route")
    @patch("views.departure_quote")
    def test_cash_and_consumption_across_opening_levels(
        self, quote, drive, match_stations
    ):
        origin = Station(
            "departure-estimate", "Departure fuel estimate", D("3.125"), -90, 35
        )
        quote.return_value = origin, {"source_id": "14", "distance_miles": 2.1}
        drive.return_value = {
            "geometry": {"coordinates": [[-90, 35], [-89, 35]]},
            "legs": [{"annotation": {"distance": [160934.4]}}],
        }
        for initial, cash, opening, stop_count in [
            (0, "31.25", "0.00", 1),
            (4, "18.75", "12.50", 1),
            (50, "0.00", "31.25", 0),
        ]:
            with self.subTest(initial=initial):
                response = self.client.post(
                    "/api/route/",
                    {"start": "35,-90", "finish": "35,-89", "initial_gallons": initial},
                    content_type="application/json",
                )
                self.assertEqual(response.status_code, 200)
                body = response.json()
                self.assertEqual(body["total_spent_usd"], cash)
                self.assertEqual(body["opening_fuel_value_usd"], opening)
                self.assertEqual(body["total_fuel_cost_usd"], "31.25")
                self.assertEqual(len(body["fuel_stops"]), stop_count)
        self.assertEqual(drive.call_count, 1)

    @patch("views.match")
    @patch("views.driving_route")
    @patch("views.departure_quote")
    def test_empty_tank_reroute_only_visits_real_stations(
        self, quote, drive, match_stations
    ):
        start, finish = (-90, 35), (-89, 35)
        origin = Station("departure-estimate", "Departure fuel estimate", D(4), *start)
        pump = Station("2", "Pump", D(3), -89.5, 35)
        quote.return_value = origin, {}
        match_stations.return_value = [(D(300), pump)]
        geo = {"coordinates": [start, finish]}
        drive.side_effect = [
            {"geometry": geo, "legs": [{"annotation": {"distance": [965606.4]}}]},
            {
                "geometry": geo,
                "legs": [{"distance": 498896.64}, {"distance": 482803.2}],
            },
        ]
        body = self.client.get(
            "/api/route/", {"start": "35,-90", "finish": "35,-89", "initial_gallons": 0}
        ).json()
        self.assertEqual(drive.call_args.args[0], [start, (pump.lon, pump.lat), finish])
        self.assertEqual([s["gallons"] for s in body["fuel_stops"]], [31, 30])
        self.assertEqual(body["total_fuel_cost_usd"], "214.00")

    def test_tls_checks_chain_and_hostname(self):
        from views import tls_context
        import ssl

        self.assertEqual(tls_context().verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(tls_context().check_hostname)
