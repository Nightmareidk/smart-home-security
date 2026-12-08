"""Measures JARVIS's history answers on a large FAKE database (Stage 2.3.6). Not part of the automatic tests.

    python tools/history_bench.py                 about 345,000 readings (8 days, 5 series, one every 10 s)
    python tools/history_bench.py --heavy         and one series with 330,000 readings on its own (a stress test)

It makes a new temporary database outside the project and OneDrive, and deletes it afterwards. Nothing real is touched:
no real database, broker, model or network. It measures, through the same code as the server:

    the rules (interpret) for history and two-part questions
    the database work of each kind of request (in the worker thread, with its time limit)
    whole answers through jarvis.run (rules only)
    the server's event loop while history questions run, and how long a fire message takes meanwhile

The results go to %LOCALAPPDATA%\\jarvis-data\\history-bench (outside Git).
"""
import argparse
import asyncio
import ctypes
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import jarvis  # noqa: E402
from app.config import Settings  # noqa: E402
from app.db import Database  # noqa: E402
from app.history import HistoryRequest  # noqa: E402
from app.hub import Hub  # noqa: E402

DAY = 86400
REQUESTS = [
    ("average 24 h", dict(metric="temperature", period="last_24_hours", statistic="average")),
    ("lowest yesterday", dict(metric="humidity", period="yesterday", statistic="minimum")),
    ("summary 7 days", dict(metric="humidity", period="last_7_days", statistic="summary")),
    ("trend last hour", dict(metric="temperature", period="last_hour", statistic="trend")),
    ("trend 7 days", dict(metric="air_quality", period="last_7_days", statistic="trend")),
    ("today vs yesterday", dict(metric="temperature", period="today", statistic="average", compare="previous_period")),
    ("7 days vs 7 before", dict(metric="humidity", period="last_7_days", statistic="average", compare="previous_period")),
    ("every plant 7 days", dict(metric="soil_moisture", period="last_7_days", statistic="minimum")),
    ("one plant trend", dict(metric="soil_moisture", period="last_6_hours", statistic="trend", plant="1")),
    ("alerts 7 days", dict(metric="alerts", period="last_7_days", statistic="summary")),
    ("door today", dict(metric="door_access", period="today", statistic="summary")),
]
QUESTIONS = [
    "What was the average temperature yesterday?", "Has the humidity been rising today?", "Was it hotter today than yesterday?",
    "Which plant had the lowest soil moisture in the last 7 days?", "How many alerts were recorded in the last 7 days?",
    "Is the door locked and security armed?", "What are the temperature and humidity?",
    "What is the temperature now compared with yesterday's average?", "What's the average humidity?",
    "What was the air pressure yesterday?",
]


def stat(values):
    values = sorted(values)
    return {"n": len(values), "median": round(statistics.median(values), 4), "p95": round(values[min(len(values) - 1, int(0.95 * len(values)))], 4),
            "max": round(values[-1], 4)}


def free_ram_mb():
    if os.name != "nt":
        return None

    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong),
                    ("pf_total", ctypes.c_ulonglong), ("pf_free", ctypes.c_ulonglong), ("v_total", ctypes.c_ulonglong),
                    ("v_free", ctypes.c_ulonglong), ("ext", ctypes.c_ulonglong)]

    s = Status()
    s.length = ctypes.sizeof(Status)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
    return {"total_mb": s.total // 2**20, "free_mb": s.free // 2**20}


def process_ram_mb():
    if os.name != "nt":
        return None

    class Counters(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("faults", ctypes.c_ulong), ("peak", ctypes.c_size_t), ("working", ctypes.c_size_t),
                    *[(f"x{i}", ctypes.c_size_t) for i in range(6)]]

    c = Counters()
    c.cb = ctypes.sizeof(Counters)
    kernel32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(Counters), ctypes.c_ulong]
    psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return {"working_set_mb": round(c.working / 2**20, 1), "peak_working_set_mb": round(c.peak / 2**20, 1)}


def gpu():
    try:
        return subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total,utilization.gpu", "--format=csv,noheader"],
                              capture_output=True, text=True, timeout=10).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def build(path: Path, now: float, heavy: bool) -> int:
    db = Database(str(path))
    rows = 0
    for metric, base in (("temp_c", 22), ("humidity", 55), ("iaq", 80), ("soil_1", 40), ("soil_2", 60)):
        data = [(now - 10 * k, metric, base + (k % 17) * 0.5) for k in range(8 * DAY // 10)]
        db._conn.executemany("INSERT INTO readings (ts, metric, value) VALUES (?, ?, ?)", data)
        rows += len(data)
    if heavy:  # 330,000 readings of one series in 7.6 days: much denser than the boards ever send
        data = [(now - 2 * k, "humidity", 40 + k % 30) for k in range(330_000)]
        db._conn.executemany("INSERT INTO readings (ts, metric, value) VALUES (?, ?, ?)", data)
        rows += len(data)
    db._conn.executemany("INSERT INTO alerts (ts, type, severity, message, data) VALUES (?, ?, ?, ?, '{}')",
                         [(now - 300 * k, ("fire", "mold_risk", "plant_dry", "node_offline")[k % 4], ("critical", "warning")[k % 2],
                           "fake alert") for k in range(2000)])
    db._conn.executemany("INSERT INTO access_log (ts, method, user, success) VALUES (?, 'keypad', NULL, ?)",
                         [(now - 600 * k, k % 3 != 0) for k in range(1000)])
    db._conn.commit()
    db._conn.close()
    return rows


async def measure(path: Path, now: float, repeat: int) -> dict:
    settings = Settings(_env_file=None, mqtt_enabled=False, db_path=str(path))
    hub = Hub(settings, Database(str(path)), lambda *a, **k: True, clock=lambda: now)
    hub.mqtt_up()
    for topic, data in (("home/env/bathroom", {"temp_c": 23.0, "humidity": 55, "iaq": 80}), ("home/sensor/fire", {"flame": False, "gas_level": 5}),
                        ("home/door/state", {"locked": True})):
        await hub.handle_message(topic, json.dumps(data).encode())
    results = {}
    for name, fields in REQUESTS:
        times = []
        for _ in range(repeat):
            t = time.perf_counter()
            await hub.history.run(HistoryRequest(**fields), now, 5.0)
            times.append(time.perf_counter() - t)
        results[name] = stat(times)
    rules = []
    for _ in range(repeat):
        for q in QUESTIONS:
            t = time.perf_counter()
            jarvis.interpret(q)
            rules.append(time.perf_counter() - t)
    whole = {}
    for q in QUESTIONS:
        times = []
        for _ in range(repeat):
            t = time.perf_counter()
            await jarvis.run(hub, q)
            times.append(time.perf_counter() - t)
        whole[q] = stat(times)

    # The event loop while five heavy questions run at once, and a fire message in the middle of them.
    lags, stop = [], asyncio.Event()

    async def ticker():
        while not stop.is_set():
            t = time.perf_counter()
            await asyncio.sleep(0.01)
            lags.append(time.perf_counter() - t - 0.01)

    tick = asyncio.ensure_future(ticker())
    questions = [asyncio.ensure_future(jarvis.run(hub, q)) for q in ("What was the humidity like in the last 7 days?",
                                                                     "Has the air quality changed in the last 7 days?",
                                                                     "Which plant had the lowest soil moisture in the last 7 days?",
                                                                     "Was the last 24 hours more humid than the 24 hours before?",
                                                                     "How many alerts were recorded in the last 7 days?")]
    await asyncio.sleep(0.01)
    t = time.perf_counter()
    await hub.handle_message("home/sensor/fire", json.dumps({"flame": True, "gas_level": 5}).encode())
    alarm = time.perf_counter() - t
    alarm_before_answers = not any(q.done() for q in questions)
    answered = await asyncio.gather(*questions)
    stop.set()
    await tick
    return {"database_work": results, "rules_interpret_seconds": stat(rules), "whole_answers_rules_only": whole,
            "during_five_heavy_questions": {"event_loop_lag": stat(lags), "fire_message_seconds": round(alarm, 4),
                                            "alarm_saved_before_any_answer": alarm_before_answers,
                                            "alert_saved": any(a["type"] == "fire" for a in hub.db.alerts(5)),
                                            "answers_ok": [r.ok for r in answered]}}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--heavy", action="store_true", help="also one series with 330,000 readings on its own")
    p.add_argument("--repeat", type=int, default=7)
    p.add_argument("--out", default=os.path.join(os.environ.get("LOCALAPPDATA", tempfile.gettempdir()), "jarvis-data", "history-bench"))
    args = p.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    folder = Path(tempfile.mkdtemp(prefix="jarvis-history-bench-"))
    if any(part.lower().startswith("onedrive") for part in folder.parts):
        p.error("the temporary folder is in OneDrive")
    try:
        path, now = folder / "demo-bench.db", time.time()
        started = time.perf_counter()
        rows = build(path, now, args.heavy)
        made = time.perf_counter() - started
        before = free_ram_mb()
        result = asyncio.run(measure(path, now, args.repeat))
        result = {"readings": rows, "database_mb": round(path.stat().st_size / 2**20, 1), "seconds_to_make": round(made, 1),
                  "heavy": args.heavy, "ram_before": before, "ram_after": free_ram_mb(), "this_process": process_ram_mb(),
                  "gpu": gpu(), **result}
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    name = out / f"history-bench{'-heavy' if args.heavy else ''}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    name.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    print("saved:", name)


if __name__ == "__main__":
    main()
