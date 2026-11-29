"""Sensor history for the analytics screen: readings grouped into time buckets, plus statistics.

Everything is worked out from the saved readings when it is asked for. Nothing extra is stored.
"""
import re
from typing import Literal

from .db import Database

RangeName = Literal["1h", "24h", "7d"]

# range name -> (length of the range, length of one bucket), both in seconds
RANGES: dict[str, tuple[int, int]] = {
    "1h": (3600, 60),
    "24h": (24 * 3600, 15 * 60),
    "7d": (7 * 24 * 3600, 2 * 3600),
}
MAIN_METRICS = ("temp_c", "humidity", "iaq")  # always in the answer, even with no readings
SOIL_METRIC = re.compile(r"soil_(0|[1-9][0-9]?)")  # plant numbers are 0 to 99, see state.py


def build(db: Database, range_name: RangeName, now: float) -> dict:
    seconds, bucket = RANGES[range_name]
    start = now - seconds
    history = db.history(MAIN_METRICS, start, now, bucket)
    plants = sorted(int(m[1]) for name, buckets in history.items() if buckets and (m := SOIL_METRIC.fullmatch(name)))
    metrics = [*MAIN_METRICS, *(f"soil_{plant}" for plant in plants)]
    return {
        "range": range_name,
        "start": start,
        "end": now,
        "bucket_seconds": bucket,
        "series": [_series(metric, history[metric]) for metric in metrics],
    }


def _series(metric: str, buckets: list[dict]) -> dict:
    """Buckets with no readings are simply not there, so a gap in the data stays a gap."""
    if not buckets:
        return {"metric": metric, "stats": None, "points": []}
    count = sum(b["count"] for b in buckets)
    return {
        "metric": metric,
        "stats": {
            "min": min(b["min"] for b in buckets),
            "max": max(b["max"] for b in buckets),
            # Total / count, not the average of the bucket averages: buckets can hold different numbers of readings.
            "avg": sum(b["total"] for b in buckets) / count,
            "count": count,
            "first_ts": min(b["first_ts"] for b in buckets),
            "last_ts": max(b["last_ts"] for b in buckets),
        },
        "points": [
            {"ts": b["bucket_ts"], "min": b["min"], "max": b["max"], "avg": b["total"] / b["count"], "count": b["count"]}
            for b in buckets
        ],
    }
