"""GET /api/analytics: history grouped into time buckets, with correct statistics.

Expected values are worked out by hand. T0 is a whole number of 2-hour buckets, so it is also a whole
number of 15-minute and 1-minute buckets.
"""
import json
import os
import threading

os.environ["HOME_MQTT_ENABLED"] = "false"
os.environ["HOME_DB_PATH"] = ":memory:"
os.environ["HOME_API_TOKEN"] = "test-token"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import Database  # noqa: E402

AUTH = {"Authorization": "Bearer test-token"}
T0 = 1_800_000_000
RANGES = [("1h", 3600, 60), ("24h", 86_400, 900), ("7d", 604_800, 7200)]


@pytest.fixture()
def client():
    # Imported here, not at the top: app.main reads its settings once, when it is first imported. This file
    # is collected before test_api.py, which needs to set its own mold setting before that happens.
    from app.main import app

    with TestClient(app) as c:
        c.hub = app.state.hub
        c.hub.now = lambda: float(T0)
        yield c


@pytest.fixture()
def file_db(tmp_path):
    """A real database file (in a temporary folder), because only files can have a second connection."""
    db = Database(str(tmp_path / "test.db"))
    yield db
    db._conn.close()


def add(client, metric, *readings):
    for ts, value in readings:
        client.hub.db.add_reading(metric, value, ts)


def get(client, range_name):
    r = client.get(f"/api/analytics?range={range_name}", headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()


def series(body, metric):
    return next(s for s in body["series"] if s["metric"] == metric)


# ---- access and input ---------------------------------------------------------


def test_the_token_is_required(client):
    assert client.get("/api/analytics?range=1h").status_code == 401
    assert client.get("/api/analytics?range=1h", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/analytics?range=1h", headers=AUTH).status_code == 200


@pytest.mark.parametrize("query", ["", "?range=", "?range=2h", "?range=1H", "?range=30d", "?range=all", "?range=3600"])
def test_a_missing_or_unknown_range_is_refused(client, query):
    assert client.get(f"/api/analytics{query}", headers=AUTH).status_code == 422


# ---- empty data ----------------------------------------------------------------


@pytest.mark.parametrize(
    "range_name, start, bucket",
    [("1h", 1_799_996_400, 60), ("24h", 1_799_913_600, 900), ("7d", 1_799_395_200, 7200)],
)
def test_an_empty_database_gives_three_empty_series(client, range_name, start, bucket):
    assert get(client, range_name) == {
        "range": range_name,
        "start": start,
        "end": T0,
        "bucket_seconds": bucket,
        "series": [
            {"metric": "temp_c", "stats": None, "points": []},
            {"metric": "humidity", "stats": None, "points": []},
            {"metric": "iaq", "stats": None, "points": []},
        ],
    }


def test_one_empty_metric_does_not_affect_the_others(client):
    add(client, "humidity", (T0 - 10, 55))
    body = get(client, "1h")
    assert series(body, "humidity")["stats"]["count"] == 1
    assert series(body, "temp_c") == {"metric": "temp_c", "stats": None, "points": []}


# ---- time limits and buckets -----------------------------------------------------


@pytest.mark.parametrize("range_name, seconds, _bucket", RANGES)
def test_both_ends_of_the_range_are_included_and_nothing_outside(client, range_name, seconds, _bucket):
    start = T0 - seconds
    add(client, "temp_c", (start - 0.001, -40), (start, 20), (T0, 24), (T0 + 0.001, 85))
    assert series(get(client, range_name), "temp_c")["stats"] == {
        "min": 20, "max": 24, "avg": 22, "count": 2, "first_ts": start, "last_ts": T0,
    }


@pytest.mark.parametrize("range_name, _seconds, bucket", RANGES)
def test_a_reading_on_a_bucket_edge_belongs_to_the_new_bucket(client, range_name, _seconds, bucket):
    add(client, "humidity", (T0 - 2 * bucket, 50), (T0 - bucket - 0.001, 60), (T0 - bucket, 70), (T0, 80))
    assert series(get(client, range_name), "humidity")["points"] == [
        {"ts": T0 - 2 * bucket, "min": 50, "max": 60, "avg": 55, "count": 2},
        {"ts": T0 - bucket, "min": 70, "max": 70, "avg": 70, "count": 1},
        {"ts": T0, "min": 80, "max": 80, "avg": 80, "count": 1},
    ]


def test_partial_first_and_last_buckets_only_use_readings_inside_the_range(client):
    # 90 s past T0, so the range starts at T0 - 3510: halfway through the bucket that starts at T0 - 3540.
    client.hub.now = lambda: T0 + 90.0
    add(client, "temp_c", (T0 - 3520, 99), (T0 - 3500, 20), (T0 + 70, 22), (T0 + 100, 99))
    body = get(client, "1h")
    assert (body["start"], body["end"]) == (T0 - 3510, T0 + 90)
    assert series(body, "temp_c")["points"] == [
        {"ts": T0 - 3540, "min": 20, "max": 20, "avg": 20, "count": 1},
        {"ts": T0 + 60, "min": 22, "max": 22, "avg": 22, "count": 1},
    ]


# ---- statistics ------------------------------------------------------------------


def test_the_average_counts_every_reading_once_even_when_buckets_are_uneven(client):
    add(client, "humidity", (T0 - 120, 10), (T0 - 110, 20), (T0 - 100, 30), (T0 - 60, 100))
    result = series(get(client, "1h"), "humidity")
    assert [(p["avg"], p["count"]) for p in result["points"]] == [(20, 3), (100, 1)]
    # (10 + 20 + 30 + 100) / 4 = 40. The average of the two bucket averages would wrongly be 60.
    assert result["stats"] == {
        "min": 10, "max": 100, "avg": 40, "count": 4, "first_ts": T0 - 120, "last_ts": T0 - 60,
    }


def test_first_and_last_times_are_the_readings_own_times_whatever_order_they_were_saved(client):
    # None of these times is the start of a bucket.
    add(client, "temp_c", (T0 - 32, 22), (T0 - 597.5, 18), (T0 - 290, 29))
    assert series(get(client, "1h"), "temp_c")["stats"] == {
        "min": 18, "max": 29, "avg": 23, "count": 3, "first_ts": T0 - 597.5, "last_ts": T0 - 32,
    }


def test_missing_time_is_left_out_but_a_real_zero_is_kept(client):
    add(client, "soil_1", (T0 - 600, 40), (T0 - 60, 0))
    result = series(get(client, "1h"), "soil_1")
    assert result["points"] == [
        {"ts": T0 - 600, "min": 40, "max": 40, "avg": 40, "count": 1},
        {"ts": T0 - 60, "min": 0, "max": 0, "avg": 0, "count": 1},
    ]
    assert result["stats"]["avg"] == 20 and result["stats"]["count"] == 2


@pytest.mark.parametrize("range_name, readings, full_bucket, full_buckets", [("24h", 8641, 90, 96), ("7d", 60_481, 720, 84)])
def test_every_reading_in_a_full_range_is_used(client, range_name, readings, full_bucket, full_buckets):
    # One reading every 10 s, with both ends included. The lowest is the oldest and the highest is the newest,
    # so leaving out either end changes the result. Everything else is 50, and so is the average.
    start = T0 - (readings - 1) * 10
    add(client, "humidity", (start, 1), *((start + i * 10, 50) for i in range(1, readings - 1)), (T0, 99))
    result = series(get(client, range_name), "humidity")
    assert result["stats"] == {"min": 1, "max": 99, "avg": 50, "count": readings, "first_ts": start, "last_ts": T0}
    assert [p["count"] for p in result["points"]] == [full_bucket] * full_buckets + [1]


# ---- plants and other metrics ----------------------------------------------------


def test_plants_are_separate_and_in_number_order(client):
    for plant, value in ((10, 30), (2, 20), (0, 5), (1, 10), (99, 60)):
        add(client, f"soil_{plant}", (T0 - 10, value))
    body = get(client, "1h")
    assert [(s["metric"], s["stats"] and s["stats"]["avg"]) for s in body["series"]] == [
        ("temp_c", None), ("humidity", None), ("iaq", None),
        ("soil_0", 5), ("soil_1", 10), ("soil_2", 20), ("soil_10", 30), ("soil_99", 60),
    ]


def test_a_plant_is_only_listed_when_it_has_readings_in_the_range(client):
    add(client, "soil_1", (T0 - 10, 50))
    add(client, "soil_2", (T0 - 7200, 40))
    assert [s["metric"] for s in get(client, "1h")["series"]][3:] == ["soil_1"]
    assert [s["metric"] for s in get(client, "24h")["series"]][3:] == ["soil_1", "soil_2"]


def test_names_that_are_not_supported_metrics_are_ignored(client):
    for name in ("soil_", "soil_x", "soil_01", "soil_100", "soil_1x", "soilx_1", "soil", "gas_level", "pressure_hpa"):
        add(client, name, (T0 - 10, 50))
    add(client, "soil_1", (T0 - 10, 50))
    assert [s["metric"] for s in get(client, "1h")["series"]] == ["temp_c", "humidity", "iaq", "soil_1"]


# ---- working with the rest of the server ------------------------------------------


def test_readings_collected_from_messages_appear_in_the_analytics(client):
    def send(topic, body):
        client.portal.call(client.hub.handle_message, topic, json.dumps(body).encode())

    send("home/env/bathroom", {"temp_c": 24.5, "humidity": 55, "iaq": 80})
    send("home/plant/soil", {"plants": [{"id": 2, "moisture_pct": 41}]})
    body = get(client, "1h")
    assert [(s["metric"], s["stats"]["avg"], s["stats"]["last_ts"]) for s in body["series"]] == [
        ("temp_c", 24.5, T0), ("humidity", 55, T0), ("iaq", 80, T0), ("soil_2", 41, T0),
    ]


def test_the_existing_readings_endpoint_still_works_the_same_way(client):
    add(client, "humidity", *((T0 - i * 10, i) for i in range(250)))
    rows = client.get("/api/readings/humidity", headers=AUTH).json()
    assert len(rows) == 200  # its default limit: the newest 200, oldest first
    assert rows[0] == {"ts": T0 - 1990, "value": 199} and rows[-1] == {"ts": T0, "value": 0}
    assert client.get("/api/readings/humidity?limit=2001", headers=AUTH).status_code == 422
    assert client.get("/api/readings/nothing_here", headers=AUTH).json() == []
    assert series(get(client, "1h"), "humidity")["stats"]["count"] == 250


def test_the_server_keeps_answering_while_analytics_is_being_worked_out(client, monkeypatch):
    started, finish = threading.Event(), threading.Event()
    real_history = client.hub.db.history

    def slow_history(*args):
        started.set()
        finish.wait(5)
        return real_history(*args)

    monkeypatch.setattr(client.hub.db, "history", slow_history)
    codes = []
    request = threading.Thread(target=lambda: codes.append(client.get("/api/analytics?range=7d", headers=AUTH).status_code))
    request.start()
    try:
        assert started.wait(5)
        assert client.get("/api/health").status_code == 200
        assert codes == []  # health was answered first, so analytics did not hold up the server
    finally:
        finish.set()
        request.join(10)
    assert codes == [200]


# ---- speed and saving at the same time ---------------------------------------------


def test_no_query_reads_the_whole_table(client):
    for metric in ("temp_c", "humidity", "iaq", "soil_1", "soil_2"):
        add(client, metric, (T0 - 10, 50))
    db, statements = client.hub.db._conn, []
    db.set_trace_callback(statements.append)
    get(client, "7d")
    db.set_trace_callback(None)
    queries = [s for s in statements if "readings" in s]
    plans = [row[3] for q in queries for row in db.execute("EXPLAIN QUERY PLAN " + q)]
    used = [p for p in plans if " readings" in p]
    assert len(queries) >= 5 and used
    assert all(p.startswith("SEARCH readings") and "idx_readings_metric_ts" in p for p in used), plans


def test_reading_history_does_not_wait_for_the_save_lock(file_db):
    file_db.add_reading("humidity", 55, T0 - 10)
    results = []
    reader = threading.Thread(target=lambda: results.append(file_db.history(("humidity",), T0 - 3600, T0, 60)), daemon=True)
    with file_db._lock:  # the lock every save uses
        reader.start()
        reader.join(5)
        finished_without_the_lock = not reader.is_alive()
    reader.join(5)
    assert finished_without_the_lock
    assert results[0]["humidity"][0]["count"] == 1


def test_a_reader_sees_one_moment_while_new_readings_are_saved(file_db):
    file_db.add_reading("humidity", 55, T0)
    count = "SELECT COUNT(*) FROM readings"
    with file_db.reader() as con:
        assert con.execute(count).fetchone()[0] == 1
        saver = threading.Thread(target=file_db.add_reading, args=("humidity", 56, T0 + 10), daemon=True)
        saver.start()
        saver.join(5)
        assert not saver.is_alive()  # the save finished while the reader was still open
        assert con.execute(count).fetchone()[0] == 1
    with file_db.reader() as con:
        assert con.execute(count).fetchone()[0] == 2


def test_a_reader_cannot_change_a_database_file(file_db):
    with file_db.reader() as con:
        with pytest.raises(Exception, match="readonly"):
            con.execute("DELETE FROM readings")


def test_no_reading_is_lost_while_analytics_requests_are_running(client, file_db, monkeypatch):
    from app.main import settings

    monkeypatch.setattr(settings, "rate_limit_per_minute", 100_000)
    client.hub.db = file_db
    file_db._conn.executemany(
        "INSERT INTO readings (ts, metric, value) VALUES (?, ?, 50)",
        [(T0 - i * 10, metric) for i in range(1, 2001) for metric in ("temp_c", "humidity", "iaq")],
    )
    file_db._conn.commit()
    clock = float(T0)
    client.hub.now = lambda: clock
    stop, bodies, errors = threading.Event(), [], []

    def keep_asking():
        try:
            while not stop.is_set():
                bodies.append(get(client, "24h"))
        except BaseException as e:  # an error in a thread would otherwise go unnoticed
            errors.append(e)

    askers = [threading.Thread(target=keep_asking) for _ in range(3)]
    for t in askers:
        t.start()
    try:
        for i in range(100):
            clock = float(T0 + i * 10)
            message = json.dumps({"temp_c": 24, "humidity": 50, "iaq": 80}).encode()
            client.portal.call(client.hub.handle_message, "home/env/bathroom", message)
    finally:
        stop.set()
        for t in askers:
            t.join(10)
    assert errors == [] and len(bodies) >= 3
    for body in bodies:
        temp, humidity, iaq = (s["stats"]["count"] for s in body["series"])
        # The three values of one message are saved one after the other, so a request can fall between them.
        assert iaq <= humidity <= temp <= iaq + 1
        assert all(sum(p["count"] for p in s["points"]) == s["stats"]["count"] for s in body["series"])
    assert [s["stats"]["count"] for s in get(client, "24h")["series"]] == [2100, 2100, 2100]
