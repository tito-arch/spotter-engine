"""
RouteService — wraps the OpenRouteService (ORS) API.

ORS free tier: https://openrouteservice.org/dev/#/api-docs
Requires OPENROUTESERVICE_API_KEY in environment.
"""

from __future__ import annotations
import os
import requests

ORS_BASE = "https://api.openrouteservice.org"


class RouteServiceError(Exception):
    pass


class RouteService:
    def __init__(self, api_key: str | None = None):
        self.api_key = api_key or os.getenv("OPENROUTESERVICE_API_KEY", "")
        if not self.api_key:
            raise RouteServiceError(
                "OPENROUTESERVICE_API_KEY is not set. "
                "Add it to your .env file."
            )

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def get_route(self, origin: str, destination: str) -> dict:
        """
        Geocode two place-name strings and return driving route info.

        Returns:
            {
                "distance_miles": float,
                "duration_hours": float,
                "polyline": [[lat, lng], ...],
                "origin_coords": [lat, lng],
                "destination_coords": [lat, lng],
            }
        """
        origin_coords = self._geocode(origin)
        dest_coords   = self._geocode(destination)

        route = self._directions(origin_coords, dest_coords)

        return {
            "distance_miles":     route["distance_miles"],
            "duration_hours":     route["duration_hours"],
            "polyline":           route["polyline"],
            "origin_coords":      origin_coords,
            "destination_coords": dest_coords,
        }

    def get_full_route(self, current: str, pickup: str, dropoff: str) -> dict:
        """
        Build the two-leg route (current→pickup, pickup→dropoff) and
        return combined data suitable for HOSCalculator.

        Returns:
            {
                "leg1_miles":          float,
                "leg1_hours":          float,
                "leg2_miles":          float,
                "leg2_hours":          float,
                "total_miles":         float,
                "polyline":            [[lat, lng], ...],   # combined
                "origin_coords":       [lat, lng],
                "destination_coords":  [lat, lng],
                "waypoint_coords":     [[lat, lng], ...],   # all three stops
            }
        """
        leg1 = self.get_route(current, pickup)
        leg2 = self.get_route(pickup, dropoff)

        # Combine polylines; remove the duplicate middle waypoint
        combined_polyline = leg1["polyline"] + leg2["polyline"][1:]

        return {
            "leg1_miles":         leg1["distance_miles"],
            "leg1_hours":         leg1["duration_hours"],
            "leg2_miles":         leg2["distance_miles"],
            "leg2_hours":         leg2["duration_hours"],
            "total_miles":        leg1["distance_miles"] + leg2["distance_miles"],
            "polyline":           combined_polyline,
            "origin_coords":      leg1["origin_coords"],
            "destination_coords": leg2["destination_coords"],
            "waypoint_coords": [
                leg1["origin_coords"],
                leg1["destination_coords"],
                leg2["destination_coords"],
            ],
        }

    # ------------------------------------------------------------------
    # ORS API calls
    # ------------------------------------------------------------------

    def _geocode(self, place: str) -> list[float]:
        """
        Convert a place name to [lat, lng] using ORS Pelias geocoding.
        Returns the top result.
        """
        url = f"{ORS_BASE}/geocode/search"
        params = {
            "api_key": self.api_key,
            "text":    place,
            "size":    1,
        }
        resp = requests.get(url, params=params, timeout=10)
        self._raise_for_status(resp, f"Geocoding '{place}'")

        features = resp.json().get("features", [])
        if not features:
            raise RouteServiceError(f"Could not geocode location: '{place}'")

        # ORS returns [lng, lat]; we normalise to [lat, lng]
        lng, lat = features[0]["geometry"]["coordinates"]
        return [lat, lng]

    def _directions(
        self,
        origin_latlon: list[float],
        dest_latlon: list[float],
    ) -> dict:
        """
        Call ORS Directions API (driving-hgv profile) and extract
        distance, duration, and decoded polyline.
        """
        url = f"{ORS_BASE}/v2/directions/driving-hgv"

        # ORS expects [lng, lat] coordinate pairs
        body = {
            "coordinates": [
                [origin_latlon[1], origin_latlon[0]],
                [dest_latlon[1],   dest_latlon[0]],
            ],
            "units": "mi",
        }
        headers = {
            "Authorization": self.api_key,
            "Content-Type":  "application/json",
        }
        resp = requests.post(url, json=body, headers=headers, timeout=15)
        self._raise_for_status(resp, "Directions API")

        data  = resp.json()
        route = data["routes"][0]["summary"]

        # ORS returns encoded polyline geometry; decode it
        encoded_geometry = data["routes"][0]["geometry"]
        polyline = self._decode_polyline(encoded_geometry)

        return {
            "distance_miles": route["distance"],        # already in miles (units=mi)
            "duration_hours": route["duration"] / 3600, # ORS returns seconds
            "polyline":       polyline,
        }

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _raise_for_status(resp: requests.Response, context: str):
        if not resp.ok:
            raise RouteServiceError(
                f"ORS error during {context}: "
                f"HTTP {resp.status_code} — {resp.text[:200]}"
            )

    @staticmethod
    def _decode_polyline(encoded: str) -> list[list[float]]:
        """
        Decode a Google-style encoded polyline string into [[lat, lng], ...].
        ORS uses the same encoding (precision=5).
        """
        coords = []
        index = lat = lng = 0

        while index < len(encoded):
            for is_lng in (False, True):
                shift = result = 0
                while True:
                    b = ord(encoded[index]) - 63
                    index += 1
                    result |= (b & 0x1F) << shift
                    shift  += 5
                    if b < 0x20:
                        break
                delta = ~(result >> 1) if (result & 1) else (result >> 1)
                if is_lng:
                    lng += delta
                else:
                    lat += delta
            coords.append([lat / 1e5, lng / 1e5])

        return coords
