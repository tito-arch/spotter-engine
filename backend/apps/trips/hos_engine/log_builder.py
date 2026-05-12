"""
log_builder.py — post-processes the HOSCalculator output into display-friendly
structures (e.g. a flat timeline sorted by absolute time, per-day ELD grids).

Kept separate from calculator.py so the core simulation stays pure.
"""

from __future__ import annotations
from typing import List


def build_timeline(schedule: dict) -> List[dict]:
    """
    Return a flat, chronologically ordered list of all events across all days.
    Each entry includes the day number alongside the event fields.
    """
    timeline = []
    for day in schedule.get("days", []):
        for event in day["events"]:
            timeline.append({
                "day": day["day"],
                **event,
            })
    return timeline


def build_eld_grid(schedule: dict) -> List[dict]:
    """
    Return a per-day summary formatted for rendering a standard ELD log grid.

    Each row represents one 15-minute block (96 blocks per day).
    status values:  off_duty | sleeper_berth | driving | on_duty_not_driving
    """
    grid_days = []

    for day in schedule.get("days", []):
        blocks = ["off_duty"] * 96  # start everything as off_duty

        for event in day["events"]:
            start_block = int(event["start_time"] * 4)           # 4 blocks per hour
            end_block   = min(96, int(event["end_time"] * 4))
            for b in range(start_block, end_block):
                blocks[b] = event["status"]

        grid_days.append({
            "day":    day["day"],
            "blocks": blocks,
            "totals": day["totals"],
        })

    return grid_days
