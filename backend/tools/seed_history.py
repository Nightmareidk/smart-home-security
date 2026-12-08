"""Make a new database full of FAKE sensor history, to try the analytics without waiting for days.

In PowerShell:
    python tools/seed_history.py --db "$env:LOCALAPPDATA\\jarvis-data\\demo-history.db"

Add --with-gaps to leave out some readings, as if the server had been switched off.

Stage 2.3.6: --known makes a small history with KNOWN answers instead, for checking JARVIS's history answers by hand
(docs/JARVIS_HISTORY.md, "Manual checks"). It prints what JARVIS should say. Every expected value in KNOWN_ANSWERS was
worked out by hand from the rows below, not by JARVIS's code. Use it at least 6 hours after midnight in the house's zone.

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
from zoneinfo import ZoneInfo  # noqa: E402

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


# ---------------------------------------------------------------- Stage 2.3.6: a history with known answers
STEP = 300  # one reading every 5 minutes, so every 5-minute coverage slot has one and no answer mentions gaps


def known_rows(now: float, zone: ZoneInfo) -> tuple[list[tuple[float, str, float]], list[tuple], list[tuple]]:
    """(readings, alerts, door access) relative to the calendar days of `now` in the house's zone. See KNOWN_ANSWERS."""
    from datetime import datetime, timedelta

    today = datetime.fromtimestamp(now, zone).date()
    midnight = lambda day: datetime(day.year, day.month, day.day, tzinfo=zone).timestamp()  # noqa: E731
    yesterday, day_before, today_start = midnight(today - timedelta(days=1)), midnight(today - timedelta(days=2)), midnight(today)
    rows: list[tuple[float, str, float]] = []
    for k in range(int((today_start - yesterday) // STEP)):  # yesterday: 288 slots (287 or 299 on a clock-change day)
        ts = yesterday + k * STEP
        rows += [(ts, "temp_c", (20.0, 22.0, 24.0)[k % 3]), (ts, "iaq", 80.0), (ts, "soil_1", 30.0), (ts, "soil_2", 60.0),
                 (ts, "humidity", 50.0 if ts < yesterday + 12 * HOUR else 60.0)]
    for k in range(int((yesterday - day_before) // STEP)):  # the day before: 18 °C all day
        rows.append((day_before + k * STEP, "temp_c", 18.0))
    k = 0
    while today_start + k * STEP <= now:  # today until now: 25 °C every 5 minutes
        ts = today_start + k * STEP
        rows.append((ts, "temp_c", 25.0))
        if ts < now - HOUR:
            rows.append((ts, "humidity", 50.0))
        k += 1
    rows += [(now - 3540 + 60 * k, "humidity", round(50 + 0.2 * k, 1)) for k in range(60)]  # the last hour: 50 -> 61.8
    rows += [(now - 6 * HOUR + STEP * k, "soil_1", 30 - 0.125 * k) for k in range(72)]  # plant 1 dries: 30 -> 21.125
    rows += [(now - 6 * HOUR + STEP * k, "soil_2", 60.0) for k in range(72)]
    hour = lambda h, m=0: yesterday + h * HOUR + m * 60  # noqa: E731
    alerts = [  # (ts, type, severity, message, acknowledged)
        (hour(9), "plant_dry", "warning", "Plant 1 is dry (20%).", 0),
        (hour(14), "fire", "critical", "Possible fire: flame sensor triggered.", 1),
        (hour(18), "mold_risk", "warning", "Mold risk: humidity 85% and 26 C for about 2 min. Switch on the fan or open a window.", 0),
        (hour(19), "mold_risk", "info", "Humidity and temperature are back to safe levels.", 0),
        (now - 20 * 60, "node_offline", "warning", "The cam board went offline.", 0),
    ]
    access = [(hour(8), "fingerprint", "demo-user", 1), (hour(12), "keypad", None, 0), (hour(18), "face", "demo-user", 1),
              (now - 2 * HOUR, "app", None, 1), (now - HOUR, "keypad", None, 0)]
    return rows, alerts, access


# Worked out by hand from known_rows (the reasoning is in the comments), never by JARVIS's code.
KNOWN_ANSWERS = (
    # yesterday: 288 readings of each, every 5 minutes; temperature 20, 22, 24, 20, 22, 24, ...
    ("What was the average temperature yesterday?", "22°C, from 288 readings (96 of each of 20, 22 and 24)"),
    ("What was the lowest temperature yesterday?", "20°C; recorded 96 times, first at 00:00 and last at 23:45 yesterday"),
    ("What was the highest temperature yesterday?", "24°C; recorded 96 times, first at 00:10 and last at 23:55 yesterday"),
    ("How much did the temperature vary yesterday?", "by 4°C, from 20°C to 24°C, across 288 readings"),
    ("What was the last temperature recorded yesterday?", "24°C at 23:55 yesterday (reading 288: 287 mod 3 = 2)"),
    ("How many temperature readings were saved yesterday?", "288"),
    ("What was the average humidity yesterday?", "55% (144 readings of 50, then 144 of 60), from 288 readings"),
    ("What was the average air quality yesterday?", "80 out of 100"),
    ("Was it warmer yesterday than the day before?", "ask as 'compare': yesterday 22°C vs the day before 18°C: 4°C higher"),
    ("Was it hotter today than yesterday?", "today so far 25°C vs yesterday 22°C (the whole day): 3°C higher today so far"),
    ("What was the average soil moisture of each plant yesterday?", "plant 1 30% and plant 2 60% (never one mixed average)"),
    ("Which plant had the lowest soil moisture yesterday?", "plant 1 30% and plant 2 60%: plant 1 had the lowest (30%)"),
    ("Has the humidity been rising in the last hour?", "rose by about 11.8 percentage points (from about 50% to 61.8%)"),
    ("What was today's highest humidity?", "61.8%, at the time the data was made (the newest reading)"),
    ("Is Plant 1's soil moisture decreasing?", "fell by about 8.9 percentage points (30% -> 21.1%) in the last 6 hours (the default)"),
    ("Has temperature been falling during the last hour?", "stayed about stable (a change of 0°C): 25°C all hour"),
    ("Were there any fire alerts yesterday?", "1 fire alert, critical, at 14:00 yesterday; it has been acknowledged"),
    ("Were there mold warnings in the last seven days?", "1 mold warning (the 'back to safe' info message is not a warning)"),
    ("How many alerts were recorded yesterday?", "4 (dry plant, fire, mold risk, and the mold 'back to safe' message)"),
    ("How many alerts were recorded today?", "1 (the cam board went offline, 20 minutes before the data was made)"),
    ("How many door access events were there yesterday?", "2 successful and 1 failed; no names"),
    ("Were there any access events today?", "1 successful (2 hours before) and 1 failed (1 hour before); no names"),
    ("What was the air pressure yesterday?", "not saved: JARVIS says so and gives no number"),
    ("When was the door last locked?", "not saved: JARVIS says so (lock changes and door opening are not recorded)"),
    ("What's the average temperature?", "a question back: which period?"),
)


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
    p.add_argument("--known", action="store_true", help="Stage 2.3.6: a small history with known answers for JARVIS")
    p.add_argument("--timezone", default="Europe/Istanbul", help="for --known: the house's zone (HOME_TIMEZONE)")
    args = p.parse_args()
    zone = None
    if args.known:
        try:
            zone = ZoneInfo(args.timezone)
        except Exception:
            p.error(f"unknown time zone: {args.timezone}")
        from datetime import datetime

        if datetime.now(zone).hour < 6 or datetime.now(zone).hour >= 23:
            p.error("use --known between 06:00 and 23:00 in the house's zone, so the last 6 hours and the last hour stay in today")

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
        now = time.time()
        if args.known:
            rows, alerts, access = known_rows(now, zone)
            con.executemany("INSERT INTO alerts (ts, type, severity, message, data, acknowledged) VALUES (?, ?, ?, ?, '{}', ?)", alerts)
            con.executemany("INSERT INTO access_log (ts, method, user, success) VALUES (?, ?, ?, ?)", access)
        else:
            rows = readings(now, args.days, args.plants, args.interval, args.with_gaps)
        saved = con.executemany("INSERT INTO readings (ts, metric, value) VALUES (?, ?, ?)", rows).rowcount
        con.commit()
    finally:
        con.close()
    if args.known:
        print(f"Made {path} with {saved:,} readings, 5 alerts and 5 door access events with known answers ({args.timezone}).")
        print("Start the server WITHOUT the simulator first: live readings change today's and the last hour's answers.")
        print("Ask JARVIS, and compare:")
        for question, expected in KNOWN_ANSWERS:
            print(f"  {question}\n      -> {expected}")
    else:
        print(f"Made {path} with {saved:,} readings over {args.days} day(s).")
    print(LABEL)
    print(f'To use it, run this in PowerShell before starting the server:\n  $env:HOME_DB_PATH = "{path}"')
    print("Close that window afterwards, so real readings are never saved in this database.")


if __name__ == "__main__":
    main()
