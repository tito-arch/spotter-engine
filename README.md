# Spotter — ELD Trip Planner (Backend)

Django REST API that takes a truck driver's current location, pickup, and dropoff and returns a complete HOS-compliant trip schedule broken down day by day.

## Stack

- Python / Django 6 + Django REST Framework
- OpenRouteService API (geocoding + routing)
- No database — stateless per-request computation

## Setup

```bash
cd backend
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then fill in your keys
python manage.py runserver
```

**.env values:**

| Key | Description |
|---|---|
| `DJANGO_SECRET_KEY` | Any long random string |
| `OPENROUTESERVICE_API_KEY` | Free at openrouteservice.org |

## API

One endpoint:

```
POST http://localhost:8000/api/trips/plan/
Content-Type: application/json

{
  "current_location":   "Chicago, IL",
  "pickup_location":    "St. Louis, MO",
  "dropoff_location":   "Dallas, TX",
  "current_cycle_used": 24.0
}
```

Returns a full day-by-day ELD schedule with driving events, mandatory rests, fuel stops, and map polyline. See `API_DOCS.md` for the complete response shape.

## HOS Rules Enforced

| Rule | Value |
|---|---|
| Max driving per shift | 11 hrs |
| On-duty window | 14 hrs (never pauses) |
| Mandatory rest | 10 hrs consecutive off-duty |
| Mandatory break | 30 min after 8 cumulative driving hrs |
| 70-hr cycle | 34-hr restart when exhausted |
| Fuel stops | Every 1,000 miles |

## Project Structure

```
backend/
├── config/              Django settings, URLs, WSGI
└── apps/trips/
    ├── views.py         POST /api/trips/plan/
    ├── serializers.py   Input validation
    └── hos_engine/
        ├── calculator.py   HOS simulation (no Django deps)
        ├── route.py        OpenRouteService wrapper
        └── log_builder.py  ELD grid / timeline helpers
```

## Tests

```bash
cd backend
python -m unittest apps.trips.test_calculator -v
```

Three test cases: short single-day trip, long multi-day haul with 34-hr restart, driver starting near the 70-hr cycle limit.
