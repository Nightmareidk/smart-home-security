"""For the browser checks only: the known history of backend/tools/seed_history.py --known (yesterday and the day before,
so the live readings of today cannot change the expected answers) in the TEST server's own database.

It refuses any database that is not in the browser test's temporary folder.
"""
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

BACKEND = Path(__file__).resolve().parents[3] / "backend"
sys.path.insert(0, str(BACKEND / "tools"))
sys.path.insert(0, str(BACKEND))

import seed_history  # noqa: E402

path = sys.argv[1]
if "jarvis-browser-test-" not in path:
    raise SystemExit("seed_known.py only writes to the browser test's own database")
zone = ZoneInfo("Europe/Istanbul")  # the server's default HOME_TIMEZONE
now = time.time()
day = datetime.fromtimestamp(now, zone)
today = datetime(day.year, day.month, day.day, tzinfo=zone).timestamp()
rows, alerts, access = seed_history.known_rows(now, zone)
c = sqlite3.connect(path)
try:
    c.execute("DELETE FROM readings WHERE ts < ?", (today,))
    c.execute("DELETE FROM access_log")
    c.executemany("INSERT INTO readings (ts, metric, value) VALUES (?, ?, ?)", [r for r in rows if r[0] < today])
    c.executemany("INSERT INTO alerts (ts, type, severity, message, data, acknowledged) VALUES (?, ?, ?, ?, '{}', ?)",
                  [a for a in alerts if a[0] < today])
    c.executemany("INSERT INTO access_log (ts, method, user, success) VALUES (?, ?, ?, ?)", [a for a in access if a[0] < today])
    c.commit()
finally:
    c.close()
print(sum(1 for r in rows if r[0] < today))
