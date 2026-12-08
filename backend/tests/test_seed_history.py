"""tools/seed_history.py makes fake history. It must never touch a database that already exists.

It is run as a real command, the way a person would run it.
"""
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app import analytics
from app.db import Database

BACKEND = Path(__file__).resolve().parent.parent
SCRIPT = BACKEND / "tools" / "seed_history.py"


def run(*args, cwd=None):
    # Stage 2.3.7: the output's encoding is fixed on both sides. In some full runs the script's output arrived as UTF-8
    # while it was read as Windows-1252, so "22°C" became "22Â°C" (the cause was not found; the script's output is right).
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True, encoding="utf-8", env=env,
                          cwd=cwd, timeout=60)


def refused(result, reason):
    assert result.returncode == 2 and reason in result.stderr, result.stderr


def query(path, sql):
    con = sqlite3.connect(path)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


# ---- refusing to run ------------------------------------------------------------


@pytest.mark.parametrize("ending", ["", "-wal", "-shm", "-journal"])
def test_an_existing_database_or_helper_file_is_never_changed(tmp_path, ending):
    target = tmp_path / "demo.db"
    existing = tmp_path / f"demo.db{ending}"
    existing.write_bytes(b"precious data")
    refused(run("--db", target), "already exists")
    assert existing.read_bytes() == b"precious data"
    assert list(tmp_path.iterdir()) == [existing]


def test_running_it_twice_does_not_add_to_the_first_database(tmp_path):
    target = tmp_path / "demo.db"
    assert run("--db", target, "--days", 1).returncode == 0
    before = target.read_bytes()
    refused(run("--db", target, "--days", 1), "already exists")
    assert target.read_bytes() == before


def test_a_database_path_must_be_given(tmp_path):
    refused(run(cwd=tmp_path), "--db")
    assert list(tmp_path.iterdir()) == []


def test_the_name_must_show_that_the_data_is_fake(tmp_path):
    refused(run("--db", tmp_path / "experiment-01.db"), "must contain 'demo'")
    refused(run("--db", tmp_path / "demo.txt"), "must end in .db")
    assert list(tmp_path.iterdir()) == []


def test_the_project_folder_is_refused_even_through_a_relative_path(tmp_path):
    for target, cwd in ((BACKEND / "data" / "demo-refused.db", tmp_path), (Path("data") / "demo-refused.db", BACKEND)):
        refused(run("--db", target, cwd=cwd), "inside the project folder")
    assert not (BACKEND / "data" / "demo-refused.db").exists()


def test_a_onedrive_folder_is_refused(tmp_path):
    refused(run("--db", tmp_path / "OneDrive - University" / "demo.db"), "is in a OneDrive folder")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("option, value", [("--days", 0), ("--days", 31), ("--plants", -1), ("--plants", 17), ("--interval", 0)])
def test_unreasonable_sizes_are_refused(tmp_path, option, value):
    refused(run("--db", tmp_path / "demo.db", option, value), option)
    assert list(tmp_path.iterdir()) == []


# ---- what it makes ----------------------------------------------------------------


def test_it_makes_labelled_data_that_the_analytics_can_use(tmp_path):
    target = tmp_path / "new folder" / "demo.db"
    started = time.time()
    result = run("--db", target, "--days", 1, "--plants", 3)
    finished = time.time()
    assert result.returncode == 0, result.stderr
    assert "FAKE" in result.stdout
    assert "FAKE" in query(target, "SELECT value FROM settings WHERE key = 'demo_data'")[0][0]

    newest = query(target, "SELECT MAX(ts) FROM readings")[0][0]
    assert started <= newest <= finished
    counts = dict(query(target, "SELECT metric, COUNT(*) FROM readings GROUP BY metric"))
    assert counts == dict.fromkeys(("temp_c", "humidity", "iaq", "soil_1", "soil_2", "soil_3"), 8640)
    pairs = "SELECT COUNT(*) FROM readings h JOIN readings t ON t.metric = 'temp_c' AND t.ts = h.ts WHERE h.metric = 'humidity'"
    assert query(target, pairs) == [(8640,)]  # like real messages, both values share one time

    db = Database(str(target))  # the server can open it
    try:
        result = {s["metric"]: s["stats"] for s in analytics.build(db, "24h", newest)["series"]}
    finally:
        db._conn.close()
    assert list(result) == ["temp_c", "humidity", "iaq", "soil_1", "soil_2", "soil_3"]
    assert all(stats["count"] == 8640 for stats in result.values())
    assert result["humidity"]["min"] < 70 < result["humidity"]["max"]  # crosses the mold limit
    assert result["soil_1"]["min"] < 25 < result["soil_1"]["max"]  # crosses the dry limit
    assert all(0 <= s["min"] and s["max"] <= 100 for s in result.values())


def test_it_can_leave_gaps_that_show_in_every_range(tmp_path):
    target = tmp_path / "demo.db"
    assert run("--db", target, "--days", 7, "--plants", 1, "--interval", 30, "--with-gaps").returncode == 0
    newest = query(target, "SELECT MAX(ts) FROM readings")[0][0]
    db = Database(str(target))
    try:
        for range_name in ("1h", "24h", "7d"):
            body = analytics.build(db, range_name, newest)
            for series in body["series"]:
                steps = [b["ts"] - a["ts"] for a, b in zip(series["points"], series["points"][1:])]
                assert max(steps) > body["bucket_seconds"], (range_name, series["metric"])
    finally:
        db._conn.close()


# ---- Stage 2.3.6: a history with known answers --------------------------------------------------------------------


def _a_zone_where_it_is_daytime() -> str:
    """A fixed-offset zone where it is between 08:00 and 20:00 now, so --known can always be tried."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    for offset in range(-12, 15):
        name = f"Etc/GMT{'+' if offset <= 0 else '-'}{abs(offset)}" if offset else "Etc/GMT"
        if 8 <= datetime.now(ZoneInfo(name)).hour < 20:
            return name
    raise AssertionError("no zone")


def test_known_history_is_made_with_its_answers_printed(tmp_path):
    target = tmp_path / "demo-known.db"
    result = run("--db", target, "--known", "--timezone", _a_zone_where_it_is_daytime())
    assert result.returncode == 0, result.stderr
    assert "What was the average temperature yesterday?" in result.stdout and "22°C, from 288 readings" in result.stdout
    assert "WITHOUT the simulator" in result.stdout
    assert query(target, "SELECT COUNT(*) FROM alerts") == [(5,)] and query(target, "SELECT COUNT(*) FROM access_log") == [(5,)]
    assert query(target, "SELECT value FROM settings WHERE key = 'demo_data'")[0][0].startswith("FAKE data")


def test_known_history_refuses_an_unknown_zone(tmp_path):
    refused(run("--db", tmp_path / "demo.db", "--known", "--timezone", "Mars/Base"), "unknown time zone")
    assert not (tmp_path / "demo.db").exists()
