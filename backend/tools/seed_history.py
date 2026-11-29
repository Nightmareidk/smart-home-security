"""Make a new database full of FAKE sensor history, to try the analytics without waiting for days.

In PowerShell:
    python tools/seed_history.py --db "$env:LOCALAPPDATA\\jarvis-data\\demo-history.db"

Add --with-gaps to leave out some readings, as if the server had been switched off.

NEVER use this data for an experiment. To keep it away from real data, the script only makes a new file. It refuses
a file that exists, a name without "demo", and any path in the project or a OneDrive folder. It ignores HOME_DB_PATH.
"""
import argparse
import math
import os
import random
import sqlite3
import sys
import time
from collections.abc import Iterator
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
PROJECT = BACKEND.parent
sys.path.insert(0, str(BACKEND))

from app.db import SCHEMA  # noqa: E402

LABEL = "FAKE data made by tools/seed_history.py. Never use it for an experiment."
HOUR = 3600
# (start, end) of each gap, in seconds before now. Each one leaves at least one empty bucket in its range.
GAPS = (
    (30 * 60, 20 * 60),  # shows in 1h
    (8 * HOUR, 6 * HOUR),  # shows in 24h
    (78 * HOUR, 72 * HOUR),  # shows in 7d
)


def problem_with(path: Path) -> str | None:
    """Why this path must not be used, or None if it is safe. Expects a full path."""
    if path.suffix.lower() != ".db":
        return "the file name must end in .db"
    if "demo" not in path.name.lower():
        return "the file name must contain 'demo', so nobody mistakes the data for real readings"
    if path.is_relative_to(PROJECT):
        return f"{path} is inside the project folder"
    if any(part.lower().startswith("onedrive") for part in path.parts):
        return f"{path} is in a OneDrive folder, and syncing can damage a database"
    for ending in ("", "-wal", "-shm", "-journal"):
        existing = path.with_name(path.name + ending)
        if os.path.lexists(existing):
            return f"{existing} already exists, and this script never changes existing files"
    return None


def readings(end: float, days: int, plants: int, interval: int, with_gaps: bool) -> Iterator[tuple[float, str, float]]:
    """Fake (ts, metric, value) rows, oldest first. The newest is at `end`."""
    rng = random.Random(1)  # the same values every time
    for i in reversed(range(days * 24 * HOUR // interval)):
        ago = i * interval
        if with_gaps and any(gap_end <= ago < gap_start for gap_start, gap_end in GAPS):
            continue
        ts = end - ago
        wave = math.sin(2 * math.pi * ago / (24 * HOUR))  # one rise and fall a day
        yield ts, "temp_c", round(24 + 2.5 * wave + rng.uniform(-0.2, 0.2), 1)
        yield ts, "humidity", round(60 + 16 * wave + rng.uniform(-1, 1), 1)
        yield ts, "iaq", float(round(80 - 8 * wave + rng.uniform(-1, 1)))
        for plant in range(1, plants + 1):
            # Dries from 60% to 16% over 22 hours, then is watered. Each plant is at a different point.
            hours_since_water = (days * 24 - ago / HOUR + 5 * plant) % 22
            yield ts, f"soil_{plant}", float(round(60 - 2 * hours_since_water))


def whole_number(low: int, high: int):
    def check(text: str) -> int:
        value = int(text)
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f"must be from {low} to {high}")
        return value

    return check


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", required=True, type=Path, help="the new file to make, for example C:\\jarvis-data\\demo-history.db")
    p.add_argument("--days", type=whole_number(1, 30), default=8, help="1 to 30 (default 8, so the 7-day view stays full for a day)")
    p.add_argument("--plants", type=whole_number(0, 16), default=2, help="0 to 16 (default 2)")
    p.add_argument("--interval", type=whole_number(1, 3600), default=10, help="seconds between readings (default 10)")
    p.add_argument("--with-gaps", action="store_true", help="leave out some readings in each range")
    args = p.parse_args()

    path = args.db.resolve()
    problem = problem_with(path)
    if problem:
        p.error(problem)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        # "x" only works if the file does not exist, even if something made it after the check above.
        path.open("x").close()
    except FileExistsError:
        p.error(f"{path} already exists, and this script never changes existing files")

    con = sqlite3.connect(path)
    try:
        con.executescript(SCHEMA)
        con.execute("INSERT INTO settings (key, value) VALUES ('demo_data', ?)", (LABEL,))
        rows = readings(time.time(), args.days, args.plants, args.interval, args.with_gaps)
        saved = con.executemany("INSERT INTO readings (ts, metric, value) VALUES (?, ?, ?)", rows).rowcount
        con.commit()
    finally:
        con.close()
    print(f"Made {path} with {saved:,} readings over {args.days} day(s).")
    print(LABEL)
    print(f'To use it, run this in PowerShell before starting the server:\n  $env:HOME_DB_PATH = "{path}"')
    print("Close that window afterwards, so real readings are never saved in this database.")


if __name__ == "__main__":
    main()
