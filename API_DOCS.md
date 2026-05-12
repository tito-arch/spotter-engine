# ELD Trip Planner — API Documentation

Base URL (local dev): `http://localhost:8000`

---

## POST `/api/trips/plan/`

The single endpoint. Given a driver's current location, pickup, dropoff, and how many cycle hours they've already used, it returns a complete HOS-compliant trip schedule broken down day by day.

### Request

**Content-Type:** `application/json`

| Field | Type | Required | Constraints | Description |
|---|---|---|---|---|
| `current_location` | string | yes | max 200 chars | Where the driver is right now |
| `pickup_location` | string | yes | max 200 chars | Where they pick up the load |
| `dropoff_location` | string | yes | max 200 chars | Where they deliver |
| `current_cycle_used` | float | yes | 0.0 – 70.0 | Hours already used in the current 8-day cycle |

```json
{
  "current_location": "Chicago, IL",
  "pickup_location": "St. Louis, MO",
  "dropoff_location": "Dallas, TX",
  "current_cycle_used": 24.0
}
```

Location strings are geocoded by OpenRouteService — city+state format works reliably. Full addresses also work.

---

### Response `200 OK`

```json
{
  "total_miles": 971.4,
  "total_duration_hours": 45.76,
  "days": [ ... ],
  "stops": [ ... ],
  "route": { ... }
}
```

#### Top-level fields

| Field | Type | Description |
|---|---|---|
| `total_miles` | float | Combined distance of both legs |
| `total_duration_hours` | float | Wall-clock hours from trip start to final delivery (includes all rests) |
| `days` | array | Day-by-day ELD schedule (see below) |
| `stops` | array | Notable stops: pickup, dropoff, fuel, restarts (see below) |
| `route` | object | Map data from OpenRouteService (see below) |

---

#### `days` array

Each entry represents one calendar day of the trip.

```json
{
  "day": 1,
  "date_offset": 0,
  "events": [
    {
      "status": "on_duty_not_driving",
      "start_time": 0.0,
      "end_time": 0.5,
      "duration": 0.5,
      "location": "Chicago, IL",
      "notes": "Pre-trip inspection"
    },
    {
      "status": "driving",
      "start_time": 0.5,
      "end_time": 7.53,
      "duration": 7.03,
      "location": "Chicago, IL → St. Louis, MO",
      "notes": "Driving"
    },
    {
      "status": "on_duty_not_driving",
      "start_time": 7.53,
      "end_time": 8.53,
      "duration": 1.0,
      "location": "St. Louis, MO",
      "notes": "Pickup — loading & paperwork"
    },
    {
      "status": "off_duty",
      "start_time": 13.0,
      "end_time": 23.0,
      "duration": 10.0,
      "location": "En route: St. Louis, MO → Dallas, TX (~42 mi in)",
      "notes": "10-hour mandatory rest"
    }
  ],
  "totals": {
    "off_duty": 10.0,
    "sleeper_berth": 0.0,
    "driving": 11.0,
    "on_duty_not_driving": 2.5
  }
}
```

**Day fields:**

| Field | Type | Description |
|---|---|---|
| `day` | int | Day number (1-indexed from trip start) |
| `date_offset` | int | Days since trip start (0-indexed, useful for calculating actual dates) |
| `events` | array | Ordered list of duty-status periods for this day |
| `totals` | object | Hours per status category for the day |

**Event fields:**

| Field | Type | Description |
|---|---|---|
| `status` | string | One of the four ELD statuses (see below) |
| `start_time` | float | Hours from midnight (0.0–24.0) |
| `end_time` | float | Hours from midnight (0.0–24.0) |
| `duration` | float | Hours (end_time − start_time) |
| `location` | string | Location label or en-route description |
| `notes` | string | Human-readable reason for this event |

**ELD status values:**

| Value | Meaning |
|---|---|
| `driving` | Truck is moving, driver is at the wheel |
| `on_duty_not_driving` | Driver on duty but not driving (inspection, pickup, dropoff, fuel) |
| `off_duty` | Driver off the clock (mandatory rest, 30-min break, 34-hr restart) |
| `sleeper_berth` | In the sleeper berth (not currently generated, reserved for future team-driving support) |

> **Note on `start_time` / `end_time`:** These are always within [0.0, 24.0] for the day they appear on. Events that span midnight are split into two records — one ending at 24.0 on day N and one starting at 0.0 on day N+1. The `(cont'd)` suffix on `notes` identifies the continuation half.

---

#### `stops` array

A flat list of all notable stops in chronological order.

```json
[
  {
    "type": "pickup",
    "location": "St. Louis, MO",
    "arrival_day": 1,
    "arrival_time": 7.53
  },
  {
    "type": "fuel",
    "location": "En route: St. Louis, MO → Dallas, TX (~42 mi in)",
    "arrival_day": 1,
    "arrival_time": 9.5
  },
  {
    "type": "dropoff",
    "location": "Dallas, TX",
    "arrival_day": 2,
    "arrival_time": 6.25
  }
]
```

**Stop fields:**

| Field | Type | Description |
|---|---|---|
| `type` | string | `pickup` \| `dropoff` \| `fuel` \| `restart` |
| `location` | string | Location label |
| `arrival_day` | int | Which day the driver arrives (matches `days[].day`) |
| `arrival_time` | float | Time of arrival in hours from midnight (0.0–24.0) |

**Stop types:**

| Type | Trigger |
|---|---|
| `pickup` | Load pickup (1 hr, on_duty_not_driving) |
| `dropoff` | Final delivery (1 hr, on_duty_not_driving) |
| `fuel` | Automatic every 1,000 miles (30 min, on_duty_not_driving) |
| `restart` | 34-hour off-duty restart when 70-hr cycle is exhausted |

---

#### `route` object

Map rendering data from OpenRouteService.

```json
{
  "polyline": [
    [41.8781, -87.6298],
    [41.7523, -87.7341],
    "... hundreds of coordinate pairs ...",
    [32.7767, -96.7970]
  ],
  "origin_coords": [41.8781, -87.6298],
  "destination_coords": [32.7767, -96.7970]
}
```

| Field | Type | Description |
|---|---|---|
| `polyline` | array of `[lat, lng]` | Full route path for drawing on a map |
| `origin_coords` | `[lat, lng]` | Driver's current location |
| `destination_coords` | `[lat, lng]` | Dropoff location |

---

### Error responses

#### `400 Bad Request` — validation failure

Returned when required fields are missing or out of range.

```json
{
  "current_cycle_used": [
    "Ensure this value is less than or equal to 70.0."
  ],
  "pickup_location": [
    "This field is required."
  ]
}
```

Keys match the offending request field. Values are arrays of error strings.

#### `502 Bad Gateway` — ORS routing failure

Returned when OpenRouteService cannot geocode a location or the routing call fails.

```json
{
  "error": "Could not geocode location: 'Nowhere, XX'"
}
```

#### `500 Internal Server Error` — unexpected error

```json
{
  "error": "Unexpected routing error: ..."
}
```

---

## HOS rules applied (for display logic)

The frontend may want to colour-code or annotate events. These are the rules the engine enforces:

| Rule | Value | Notes |
|---|---|---|
| Max driving per shift | 11 hrs | Resets after 10-hr off-duty break |
| On-duty window | 14 hrs | Starts on first duty event; never pauses for breaks |
| Mandatory rest | 10 hrs consecutive off-duty | Required before next driving shift |
| Mandatory break | 30 min after 8 hrs cumulative driving | Resets cumulative driving counter |
| Cycle limit | 70 hrs / 8 days | Triggers 34-hr restart when hit |
| Fuel stops | Every 1,000 miles | 30 min each, on_duty_not_driving |
| Pickup / dropoff | 1 hr each | on_duty_not_driving |
| Pre-trip inspection | 30 min | Always first event of the trip |

> The 11-hr driving rule is per **shift window**, not per calendar day. A calendar day can show more than 11 hrs of driving if two separate windows (each preceded by a 10-hr rest) fall on the same day. This is legal and expected.

---

## Quick integration example (JavaScript)

```js
const response = await fetch('http://localhost:8000/api/trips/plan/', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({
    current_location: 'Chicago, IL',
    pickup_location: 'St. Louis, MO',
    dropoff_location: 'Dallas, TX',
    current_cycle_used: 24.0,
  }),
});

if (!response.ok) {
  const err = await response.json();
  // err is { error: string } for 500/502, or { field: [messages] } for 400
  throw new Error(JSON.stringify(err));
}

const schedule = await response.json();

// Draw the route
drawPolyline(schedule.route.polyline);

// Render each day's ELD grid
for (const day of schedule.days) {
  renderDayGrid(day.day, day.events, day.totals);
}

// Pin the stops on the map
for (const stop of schedule.stops) {
  pinStop(stop.type, stop.location);
}
```

---

## Running the server locally

```bash
cd backend
cp .env.example .env      # add your OPENROUTESERVICE_API_KEY
pip install -r requirements.txt
python manage.py runserver
# → http://localhost:8000
```
