"""
HOSCalculator — Hours of Service simulation engine.

All rules derive from 49 CFR Part 395 (FMCSA property-carrying driver rules).
No Django imports; this module is standalone and fully unit-testable.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import List, Optional

# ---------------------------------------------------------------------------
# HOS Constants (49 CFR §395.3)
# ---------------------------------------------------------------------------

MAX_DRIVING_HOURS = 11.0        # 11-hour driving limit per shift
MAX_WINDOW_HOURS = 14.0         # 14-hour on-duty window; once started it never pauses
REQUIRED_OFF_DUTY = 10.0        # must take 10 consecutive off-duty hours before next shift
BREAK_AFTER_HOURS = 8.0         # mandatory 30-min break once 8 hours of driving accumulate
BREAK_DURATION = 0.5            # 30-minute break
MAX_CYCLE_HOURS = 70.0          # 70-hour/8-day rule (property carriers on 7/8-day schedule)
RESTART_DURATION = 34.0         # 34-hour restart resets the 70-hr cycle counter
FUEL_INTERVAL_MILES = 1000.0    # practical fuel stop every 1,000 miles
FUEL_STOP_DURATION = 0.5        # 30 min for fueling (on_duty_not_driving)
PICKUP_DURATION = 1.0           # 1 hour for loading / pickup paperwork
DROPOFF_DURATION = 1.0          # 1 hour for unloading / dropoff paperwork
PRE_TRIP_INSPECTION = 0.5       # 30-min pre-trip inspection (on_duty_not_driving, §396.13)

# Assumed average highway speed when only distance is known (no ORS duration available)
DEFAULT_SPEED_MPH = 55.0


# ---------------------------------------------------------------------------
# Internal data structures
# ---------------------------------------------------------------------------

@dataclass
class _Event:
    """A single duty-status period."""
    status: str          # driving | on_duty_not_driving | off_duty | sleeper_berth
    abs_start: float     # absolute hours from trip start (can exceed 24)
    abs_end: float
    location: str
    notes: str

    @property
    def duration(self) -> float:
        return self.abs_end - self.abs_start


@dataclass
class _Stop:
    """A notable stop (pickup, dropoff, fuel, restart)."""
    stop_type: str       # pickup | dropoff | fuel | restart
    location: str
    abs_time: float      # arrival time (absolute)


@dataclass
class _DriveSegment:
    """A continuous drive from one place to another."""
    miles: float
    speed_mph: float     # derived from ORS duration, or DEFAULT_SPEED_MPH
    origin: str
    destination: str


# ---------------------------------------------------------------------------
# Simulator state (mutable, kept in one place for clarity)
# ---------------------------------------------------------------------------

@dataclass
class _State:
    cycle_hours_used: float          # hours already used in current 8-day cycle
    abs_time: float = 0.0            # absolute hours since trip start
    driving_hours_today: float = 0.0
    # The 14-hr window starts the moment the driver first comes on duty.
    # It never pauses — not for breaks, not for fuel stops.
    duty_window_start: Optional[float] = None  # abs_time when current window opened
    cumulative_driving_since_break: float = 0.0
    miles_since_fuel: float = 0.0
    # Calendar-day driving tracks hours driven since the last midnight.
    # Unlike driving_hours_today (which resets after every 10-hr rest),
    # this only resets when abs_time crosses into a new calendar day.
    # It prevents two separate shift windows in the same calendar day from
    # combining to exceed 11 hours of driving on that day.
    driving_hours_calendar_day: float = 0.0
    calendar_day_index: int = 0      # int(abs_time // 24); updated on midnight crossing

    @property
    def window_elapsed(self) -> float:
        """Hours elapsed in the current 14-hr on-duty window."""
        if self.duty_window_start is None:
            return 0.0
        return self.abs_time - self.duty_window_start

    def open_window_if_needed(self):
        """Mark the start of the 14-hr window the first time duty begins."""
        if self.duty_window_start is None:
            self.duty_window_start = self.abs_time

    def reset_after_rest(self):
        """Reset shift counters after a qualifying off-duty rest.
        Does NOT reset driving_hours_calendar_day — that only resets at midnight."""
        self.driving_hours_today = 0.0
        self.duty_window_start = None
        self.cumulative_driving_since_break = 0.0

    def sync_calendar_day(self):
        """Detect a midnight crossing and reset the calendar-day driving counter."""
        new_day = int(self.abs_time // 24)
        if new_day > self.calendar_day_index:
            self.driving_hours_calendar_day = 0.0
            self.calendar_day_index = new_day


# ---------------------------------------------------------------------------
# Main calculator
# ---------------------------------------------------------------------------

class HOSCalculator:
    """
    Simulates a truck driver's Hours of Service schedule for a given trip.

    Usage:
        calc = HOSCalculator()
        result = calc.calculate(input_data, route_data)

    `route_data` comes from RouteService.get_full_route() and provides
    real distances and durations for each leg.
    """

    def calculate(self, input_data: dict, route_data: dict) -> dict:
        """
        Run the full HOS simulation.

        input_data keys:
            current_location    (str)
            pickup_location     (str)
            dropoff_location    (str)
            current_cycle_used  (float, hours already used in the 8-day cycle)

        route_data keys (from RouteService):
            leg1_miles, leg1_hours   — current → pickup
            leg2_miles, leg2_hours   — pickup → dropoff
            polyline                 — full route polyline (passed through)
            origin_coords            — [lat, lng]
            destination_coords       — [lat, lng]
        """
        current_loc = input_data["current_location"]
        pickup_loc  = input_data["pickup_location"]
        dropoff_loc = input_data["dropoff_location"]

        leg1_miles = float(route_data["leg1_miles"])
        leg1_hours = float(route_data["leg1_hours"])
        leg2_miles = float(route_data["leg2_miles"])
        leg2_hours = float(route_data["leg2_hours"])

        # Derive average speed per leg; fall back to default if ORS gave us zero
        speed1 = (leg1_miles / leg1_hours) if leg1_hours > 0 else DEFAULT_SPEED_MPH
        speed2 = (leg2_miles / leg2_hours) if leg2_hours > 0 else DEFAULT_SPEED_MPH

        state = _State(cycle_hours_used=float(input_data["current_cycle_used"]))
        events: List[_Event] = []
        stops:  List[_Stop]  = []

        # --- Pre-trip inspection (on-duty, not driving) -------------------------
        # Required by §396.13 before every trip; counts against the 14-hr window
        # and the 70-hr cycle, but NOT against the 11-hr driving limit.
        state.open_window_if_needed()
        self._add_event(events, "on_duty_not_driving", state, PRE_TRIP_INSPECTION,
                        current_loc, "Pre-trip inspection")
        state.abs_time += PRE_TRIP_INSPECTION
        state.cycle_hours_used += PRE_TRIP_INSPECTION

        # --- Build the ordered list of drive/stop tasks -------------------------
        segments = [
            _DriveSegment(leg1_miles, speed1, current_loc, pickup_loc),
            None,  # sentinel: pickup stop
            _DriveSegment(leg2_miles, speed2, pickup_loc, dropoff_loc),
            None,  # sentinel: dropoff stop
        ]

        segment_index = 0
        pickup_done   = False

        for task in segments:
            if task is None:
                # Determine which stop this is
                if not pickup_done:
                    self._do_stop(events, stops, state, PICKUP_DURATION,
                                  pickup_loc, "pickup", "Pickup — loading & paperwork")
                    pickup_done = True
                else:
                    self._do_stop(events, stops, state, DROPOFF_DURATION,
                                  dropoff_loc, "dropoff", "Dropoff — unloading & paperwork")
            else:
                self._simulate_drive(events, stops, state, task)

        # --- Build output -------------------------------------------------------
        total_miles = leg1_miles + leg2_miles
        total_hours = state.abs_time  # wall-clock hours from start to end of last event

        return {
            "total_miles": round(total_miles, 1),
            "total_duration_hours": round(total_hours, 2),
            "days": self._build_days(events),
            "stops": self._format_stops(stops),
            "route": {
                "polyline": route_data.get("polyline", []),
                "origin_coords": route_data.get("origin_coords"),
                "destination_coords": route_data.get("destination_coords"),
            },
        }

    # ------------------------------------------------------------------
    # Drive simulation
    # ------------------------------------------------------------------

    def _simulate_drive(
        self,
        events: List[_Event],
        stops: List[_Stop],
        state: _State,
        seg: _DriveSegment,
    ):
        """
        Work through a drive segment in chunks, inserting mandatory rest,
        breaks, and fuel stops wherever HOS rules require them.
        """
        miles_remaining = seg.miles

        while miles_remaining > 1e-6:  # epsilon to avoid float drift at zero

            # ── Midnight crossing — sync calendar-day counter ─────────────
            # Must run first each iteration so every check below sees the
            # correct driving_hours_calendar_day for the current date.
            state.sync_calendar_day()

            # ── 70-hr cycle limit ─────────────────────────────────────────
            # Once the driver hits 70 hrs on duty in 8 days they must stop.
            # A 34-hr restart resets the clock (§395.3(c)).
            if state.cycle_hours_used >= MAX_CYCLE_HOURS:
                loc = self._en_route(seg, miles_remaining)
                self._add_event(events, "off_duty", state, RESTART_DURATION,
                                loc, "34-hour restart (cycle reset)")
                stops.append(_Stop("restart", loc, state.abs_time))
                state.abs_time += RESTART_DURATION
                state.cycle_hours_used = 0.0
                state.reset_after_rest()
                continue  # re-evaluate all limits from the top after a 34-hr gap

            # ── Daily shift limits ────────────────────────────────────────
            # If the driver has used up 11 hrs of driving OR the 14-hr window
            # has expired, they must take a 10-hr off-duty break before driving again.
            if (state.driving_hours_today >= MAX_DRIVING_HOURS or
                    state.window_elapsed >= MAX_WINDOW_HOURS):
                loc = self._en_route(seg, miles_remaining)
                self._add_event(events, "off_duty", state, REQUIRED_OFF_DUTY,
                                loc, "10-hour mandatory rest")
                state.abs_time += REQUIRED_OFF_DUTY
                # Off-duty time does NOT add to the cycle (§395.2 definition of on-duty time)
                state.reset_after_rest()
                continue  # re-evaluate all limits after the rest period

            # ── Calendar-day driving cap ──────────────────────────────────
            # A driver can have two separate shift windows on the same calendar
            # day (if a 10-hr rest ends before midnight). Without this check the
            # second window would push the calendar day's driving total past 11 hrs.
            # Fix: if today's 11-hr calendar allowance is exhausted, sit off-duty
            # until midnight then let the next calendar day begin fresh.
            if state.driving_hours_calendar_day >= MAX_DRIVING_HOURS - 1e-6:
                hours_to_midnight = 24.0 - (state.abs_time % 24)
                if hours_to_midnight > 1e-6:
                    loc = self._en_route(seg, miles_remaining)
                    self._add_event(events, "off_duty", state, hours_to_midnight,
                                    loc, "Off duty — waiting for next calendar day")
                    state.abs_time += hours_to_midnight
                # Crossing midnight resets the counter
                state.driving_hours_calendar_day = 0.0
                state.calendar_day_index = int(state.abs_time // 24)
                continue

            # ── 30-minute break ───────────────────────────────────────────
            # After 8 cumulative hours of driving without a 30-min break
            # the driver must stop (§395.3(a)(3)(ii)).
            if state.cumulative_driving_since_break >= BREAK_AFTER_HOURS:
                loc = self._en_route(seg, miles_remaining)
                self._add_event(events, "off_duty", state, BREAK_DURATION,
                                loc, "30-minute mandatory break (8-hr rule)")
                state.abs_time += BREAK_DURATION
                # The break itself does NOT count as on-duty, so no cycle increment
                state.cumulative_driving_since_break = 0.0
                # The break DOES consume window time (window never pauses)
                # duty_window_start stays unchanged; window_elapsed auto-increases
                continue  # re-evaluate limits after break (window may now be expired)

            # ── Calculate the largest chunk we can drive right now ────────
            hours_until_11hr   = MAX_DRIVING_HOURS - state.driving_hours_today
            hours_until_14hr   = MAX_WINDOW_HOURS  - state.window_elapsed
            hours_until_break  = BREAK_AFTER_HOURS - state.cumulative_driving_since_break
            miles_until_fuel   = FUEL_INTERVAL_MILES - state.miles_since_fuel
            hours_until_fuel   = miles_until_fuel / seg.speed_mph
            hours_to_dest      = miles_remaining  / seg.speed_mph
            # Cap at the remaining calendar-day budget so no single chunk crosses
            # midnight — this keeps driving_hours_calendar_day accurate and ensures
            # _build_days never needs to split a driving event across two days.
            hours_until_cal    = MAX_DRIVING_HOURS - state.driving_hours_calendar_day
            hours_until_midnight = 24.0 - (state.abs_time % 24)
            if hours_until_midnight < 1e-6:
                hours_until_midnight = 24.0  # already exactly at midnight

            drive_hours = min(
                hours_until_11hr,
                hours_until_14hr,
                hours_until_break,
                hours_until_fuel,
                hours_to_dest,
                hours_until_cal,
                hours_until_midnight,
            )

            # Guard against floating-point edge cases that could give us a
            # zero or negative chunk and spin the loop forever.
            if drive_hours < 1e-6:
                continue

            drive_miles = drive_hours * seg.speed_mph

            # ── Emit the driving event ────────────────────────────────────
            location_label = f"{seg.origin} → {seg.destination}"
            self._add_event(events, "driving", state, drive_hours,
                            location_label, "Driving")

            state.abs_time                       += drive_hours
            state.driving_hours_today            += drive_hours
            state.cumulative_driving_since_break += drive_hours
            state.cycle_hours_used               += drive_hours
            state.miles_since_fuel               += drive_miles
            state.driving_hours_calendar_day     += drive_hours
            miles_remaining                      -= drive_miles

            # ── Fuel stop check ───────────────────────────────────────────
            # Insert a fuel stop whenever we cross the 1,000-mile mark.
            # Fuel stops are on_duty_not_driving and count against the cycle
            # and the 14-hr window, but NOT the 11-hr driving limit.
            if state.miles_since_fuel >= FUEL_INTERVAL_MILES - 1e-6 and miles_remaining > 1e-6:
                fuel_loc = self._en_route(seg, miles_remaining)
                self._add_event(events, "on_duty_not_driving", state, FUEL_STOP_DURATION,
                                fuel_loc, "Fuel stop")
                stops.append(_Stop("fuel", fuel_loc, state.abs_time))
                state.abs_time         += FUEL_STOP_DURATION
                state.cycle_hours_used += FUEL_STOP_DURATION
                state.miles_since_fuel  = 0.0

    # ------------------------------------------------------------------
    # Stop handling
    # ------------------------------------------------------------------

    def _do_stop(
        self,
        events: List[_Event],
        stops: List[_Stop],
        state: _State,
        duration: float,
        location: str,
        stop_type: str,
        notes: str,
    ):
        """Handle a pickup or dropoff stop."""
        # Check daily window before spending time on a stop
        if state.window_elapsed >= MAX_WINDOW_HOURS:
            self._add_event(events, "off_duty", state, REQUIRED_OFF_DUTY,
                            location, "10-hour mandatory rest")
            state.abs_time += REQUIRED_OFF_DUTY
            state.reset_after_rest()

        # Ensure window is open (should be, but guard anyway)
        state.open_window_if_needed()

        self._add_event(events, "on_duty_not_driving", state, duration, location, notes)
        stops.append(_Stop(stop_type, location, state.abs_time))
        state.abs_time         += duration
        state.cycle_hours_used += duration

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _add_event(
        events: List[_Event],
        status: str,
        state: _State,
        duration: float,
        location: str,
        notes: str,
    ):
        """Append a new event using current absolute time as start."""
        # Open the 14-hr window the first time the driver comes on duty
        if status in ("driving", "on_duty_not_driving"):
            state.open_window_if_needed()

        events.append(_Event(
            status=status,
            abs_start=state.abs_time,
            abs_end=state.abs_time + duration,
            location=location,
            notes=notes,
        ))

    @staticmethod
    def _en_route(seg: _DriveSegment, miles_remaining: float) -> str:
        """Return a human-readable 'en route' label for a mid-segment stop."""
        miles_done = seg.miles - miles_remaining
        return f"En route: {seg.origin} → {seg.destination} (~{miles_done:.0f} mi in)"

    # ------------------------------------------------------------------
    # Output builders
    # ------------------------------------------------------------------

    @staticmethod
    def _build_days(events: List[_Event]) -> List[dict]:
        """
        Convert the flat absolute-time event list into a per-day structure.

        A single event that spans midnight is split into two partial events,
        one on each day, so that every event's start_time and end_time fit
        within [0.0, 24.0].
        """
        # Split events that cross midnight
        split_events: List[dict] = []
        for ev in events:
            day_start = int(ev.abs_start // 24)
            day_end   = int(ev.abs_end   // 24)

            if day_start == day_end:
                split_events.append({
                    "day": day_start + 1,
                    "status": ev.status,
                    "start_time": round(ev.abs_start % 24, 4),
                    "end_time":   round(ev.abs_end   % 24, 4),
                    "duration":   round(ev.duration, 4),
                    "location":   ev.location,
                    "notes":      ev.notes,
                })
            else:
                # Part 1: beginning of the event, ends at midnight on day_start.
                # No special label — this IS the start of the event.
                midnight = (day_start + 1) * 24.0
                part1_dur = midnight - ev.abs_start
                split_events.append({
                    "day": day_start + 1,
                    "status": ev.status,
                    "start_time": round(ev.abs_start % 24, 4),
                    "end_time":   24.0,
                    "duration":   round(part1_dur, 4),
                    "location":   ev.location,
                    "notes":      ev.notes,
                })
                # Part 2: continuation on day_end — this is the part that crossed
                # midnight from the previous day, so it earns the cont'd label.
                part2_dur = ev.abs_end - midnight
                split_events.append({
                    "day": day_end + 1,
                    "status": ev.status,
                    "start_time": 0.0,
                    "end_time":   round(ev.abs_end % 24, 4),
                    "duration":   round(part2_dur, 4),
                    "location":   ev.location,
                    "notes":      ev.notes + " (cont'd from previous day)",
                })

        # Group by day number
        days_map: dict = {}
        for e in split_events:
            d = e["day"]
            if d not in days_map:
                days_map[d] = []
            days_map[d].append(e)

        # Build final day objects with totals
        result = []
        for day_num in sorted(days_map.keys()):
            day_events = days_map[day_num]
            totals = {
                "off_duty": 0.0,
                "sleeper_berth": 0.0,
                "driving": 0.0,
                "on_duty_not_driving": 0.0,
            }
            for e in day_events:
                totals[e["status"]] = round(totals[e["status"]] + e["duration"], 4)

            result.append({
                "day": day_num,
                "date_offset": day_num - 1,
                "events": [
                    {
                        "status":     e["status"],
                        "start_time": e["start_time"],
                        "end_time":   e["end_time"],
                        "duration":   e["duration"],
                        "location":   e["location"],
                        "notes":      e["notes"],
                    }
                    for e in day_events
                    if e["duration"] > 0
                ],
                "totals": totals,
            })

        return result

    @staticmethod
    def _format_stops(stops: List[_Stop]) -> List[dict]:
        """Convert internal _Stop objects into the output dict format."""
        result = []
        for s in stops:
            day = int(s.abs_time // 24) + 1
            time_of_day = round(s.abs_time % 24, 4)
            result.append({
                "type":         s.stop_type,
                "location":     s.location,
                "arrival_day":  day,
                "arrival_time": time_of_day,
            })
        return result
