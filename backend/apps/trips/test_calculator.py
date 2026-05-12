"""
Unit tests for HOSCalculator.

Run with:  python -m pytest apps/trips/test_calculator.py -v
           (or: python manage.py test apps.trips)

No Django setup needed — calculator.py has zero Django dependencies.
"""

import sys
import os
import unittest

# Allow running from the backend/ directory without installing the package
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from apps.trips.hos_engine.calculator import (
    HOSCalculator,
    MAX_DRIVING_HOURS,
    MAX_WINDOW_HOURS,
    REQUIRED_OFF_DUTY,
    BREAK_AFTER_HOURS,
    MAX_CYCLE_HOURS,
    FUEL_INTERVAL_MILES,
    PRE_TRIP_INSPECTION,
)


def _make_route(leg1_miles, leg1_hours, leg2_miles, leg2_hours):
    """Build a minimal route_data dict for the calculator."""
    return {
        "leg1_miles": leg1_miles,
        "leg1_hours": leg1_hours,
        "leg2_miles": leg2_miles,
        "leg2_hours": leg2_hours,
        "polyline": [],
        "origin_coords": [0.0, 0.0],
        "destination_coords": [0.0, 0.0],
    }


def _make_input(cycle_used=0.0):
    return {
        "current_location": "Chicago, IL",
        "pickup_location":  "St. Louis, MO",
        "dropoff_location": "Dallas, TX",
        "current_cycle_used": cycle_used,
    }


def _all_events(schedule):
    """Flatten all events across all days into a single list."""
    events = []
    for day in schedule["days"]:
        events.extend(day["events"])
    return events


def _total_driving(schedule):
    return sum(d["totals"]["driving"] for d in schedule["days"])


def _total_off_duty(schedule):
    return sum(d["totals"]["off_duty"] for d in schedule["days"])


class TestShortTrip(unittest.TestCase):
    """
    Case 1 — Short trip that fits in a single driving shift.

    Chicago → St. Louis: ~300 miles / ~4.5 hrs
    St. Louis → Springfield, MO:  ~215 miles / ~3.5 hrs
    Total driving: ~8 hrs — well under the 11-hr limit.
    Cycle starts fresh (0 hrs used).
    Expected: completes in 1 day, no mandatory rest inserted.
    """

    def setUp(self):
        route = _make_route(
            leg1_miles=300, leg1_hours=4.5,
            leg2_miles=215, leg2_hours=3.5,
        )
        self.schedule = HOSCalculator().calculate(_make_input(cycle_used=0.0), route)

    def test_completes_in_one_day(self):
        self.assertEqual(len(self.schedule["days"]), 1,
                         "Short trip should finish in a single day")

    def test_driving_under_11_hours(self):
        driving = _total_driving(self.schedule)
        self.assertLessEqual(driving, MAX_DRIVING_HOURS,
                             f"Driving hours {driving} exceed 11-hr limit")

    def test_no_mandatory_rest_inserted(self):
        rests = [e for e in _all_events(self.schedule)
                 if "mandatory rest" in e["notes"].lower()]
        self.assertEqual(len(rests), 0,
                         "No mandatory 10-hr rest should appear in a short trip")

    def test_no_day_exceeds_11_driving_hours(self):
        for day in self.schedule["days"]:
            self.assertLessEqual(
                day["totals"]["driving"], MAX_DRIVING_HOURS + 1e-6,
                f"Day {day['day']} has {day['totals']['driving']:.4f} driving hrs",
            )

    def test_correct_stop_types(self):
        stop_types = [s["type"] for s in self.schedule["stops"]]
        self.assertIn("pickup",  stop_types)
        self.assertIn("dropoff", stop_types)

    def test_total_miles(self):
        self.assertAlmostEqual(self.schedule["total_miles"], 515.0, places=0)


class TestLongTripWithRestart(unittest.TestCase):
    """
    Case 2 — Long haul exceeding 70 hrs of cycle time.

    Two legs of 1,100 miles each (2,200 miles total).
    Driver starts with 0 hrs used, but the trip is long enough that
    after several driving days the 70-hr cycle limit is reached,
    forcing a 34-hr restart.

    We give the driver a very high cycle starting point (65 hrs) so the
    restart is guaranteed to trigger early in the trip.
    """

    def setUp(self):
        route = _make_route(
            leg1_miles=1100, leg1_hours=20.0,
            leg2_miles=1100, leg2_hours=20.0,
        )
        # 65 hrs already used — just 5 hrs remain before cycle cap
        self.schedule = HOSCalculator().calculate(_make_input(cycle_used=65.0), route)

    def test_restart_event_present(self):
        restart_events = [e for e in _all_events(self.schedule)
                          if "34-hour restart" in e["notes"]]
        self.assertGreater(len(restart_events), 0,
                           "A 34-hour restart should be inserted when cycle limit is hit")

    def test_restart_stop_recorded(self):
        restart_stops = [s for s in self.schedule["stops"] if s["type"] == "restart"]
        self.assertGreater(len(restart_stops), 0)

    def test_no_day_exceeds_11_driving_hours(self):
        for day in self.schedule["days"]:
            self.assertLessEqual(
                day["totals"]["driving"], MAX_DRIVING_HOURS + 1e-6,
                f"Day {day['day']} has {day['totals']['driving']:.4f} driving hrs — exceeds 11-hr limit",
            )

    def test_day_totals_sum_to_24(self):
        for day in self.schedule["days"][:-1]:  # all days except the last (trip may end mid-day)
            total = sum(day["totals"].values())
            self.assertAlmostEqual(total, 24.0, places=3,
                                   msg=f"Day {day['day']} totals sum to {total:.4f}, expected 24.0")

    def test_fuel_stops_present(self):
        fuel_stops = [s for s in self.schedule["stops"] if s["type"] == "fuel"]
        # Two legs of 1,100 miles → at least 2 fuel stops (one per leg)
        self.assertGreaterEqual(len(fuel_stops), 2,
                                "Expected at least 2 fuel stops for a 2,200-mile trip")

    def test_spans_multiple_days(self):
        self.assertGreater(len(self.schedule["days"]), 1,
                           "A 2,200-mile trip should span more than one day")


class TestCycleLimitHitEarly(unittest.TestCase):
    """
    Case 3 — Driver starts with 60 hours already used in the cycle.

    Legs: 400 mi / 6 hrs each (manageable per-day distance).
    With only 10 hrs left in the cycle before the 70-hr cap, the driver
    will hit the cycle limit partway through leg 1 and must take a
    34-hr restart before finishing the trip.
    """

    def setUp(self):
        route = _make_route(
            leg1_miles=400, leg1_hours=6.0,
            leg2_miles=400, leg2_hours=6.0,
        )
        self.schedule = HOSCalculator().calculate(_make_input(cycle_used=60.0), route)

    def test_restart_triggered(self):
        restart_events = [e for e in _all_events(self.schedule)
                          if "34-hour restart" in e["notes"]]
        self.assertGreater(len(restart_events), 0,
                           "Cycle limit should force a 34-hr restart with 60 hrs pre-used")

    def test_driving_never_exceeds_daily_limit(self):
        for day in self.schedule["days"]:
            self.assertLessEqual(
                day["totals"]["driving"], MAX_DRIVING_HOURS + 1e-6,
                f"Day {day['day']} driving hours exceed 11-hr limit",
            )

    def test_all_days_have_events(self):
        for day in self.schedule["days"]:
            self.assertGreater(len(day["events"]), 0,
                               f"Day {day['day']} has no events")

    def test_no_day_exceeds_11_driving_hours(self):
        for day in self.schedule["days"]:
            self.assertLessEqual(
                day["totals"]["driving"], MAX_DRIVING_HOURS + 1e-6,
                f"Day {day['day']} has {day['totals']['driving']:.4f} driving hrs",
            )

    def test_pretip_inspection_present(self):
        events = _all_events(self.schedule)
        inspection = [e for e in events if "pre-trip inspection" in e["notes"].lower()]
        self.assertEqual(len(inspection), 1,
                         "Exactly one pre-trip inspection should appear at trip start")

    def test_schedule_output_shape(self):
        self.assertIn("total_miles",          self.schedule)
        self.assertIn("total_duration_hours", self.schedule)
        self.assertIn("days",                 self.schedule)
        self.assertIn("stops",                self.schedule)
        self.assertIn("route",                self.schedule)


if __name__ == "__main__":
    unittest.main(verbosity=2)
