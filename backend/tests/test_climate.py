"""Each climate sensor on its own, what is saved from it, and the mold timer.

These tests send messages through the real Hub into a real database. Only the clocks are pretend ones.
"""
import asyncio
import itertools

import pytest

from app import analytics
from app.db import Database
from house import House

ENV, SOIL, FIRE = "home/env/bathroom", "home/plant/soil", "home/sensor/fire"
# The name in a message, the name in an answer, an earlier value and a newer one.
SENSORS = {
    "temp_c": ("temperature", 24.0, 25.3),
    "humidity": ("humidity", 52.0, 65.0),
    "iaq": ("air_quality", 80.0, 71.0),
    "pressure_hpa": ("pressure", 1011.0, 1002.0),
}
BEFORE = {key: before for key, (_, before, _) in SENSORS.items()}
AFTER = {key: after for key, (_, _, after) in SENSORS.items()}
BAD = ["hot", "24", True, False, [24], {"v": 24}, float("nan"), float("inf"), float("-inf"), -1e9, 1e9, 10**400]
SAVED = ("temp_c", "humidity", "iaq")  # air pressure has never been saved


@pytest.fixture(scope="module")
def loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture()
def house(loop):
    return House(loop)


def readings(house):
    """{"temp_c": (value, status, age)} and so on, from the tools that JARVIS and the app use."""
    found = house.hub.tools.get_environment_status()["readings"]
    return {key: tuple(found[name][part] for part in ("value", "status", "age_seconds")) for key, (name, _, _) in SENSORS.items()}


def statuses(house):
    return [status for _, status, _ in list(readings(house).values())[:2]]


def saved(house, metric):
    return [(r["ts"] - 1_000_000, r["value"]) for r in house.db.readings(metric, 1000)]


# ---- each sensor on its own --------------------------------------------------------------------------------


@pytest.mark.parametrize("sent", [c for n in range(5) for c in itertools.combinations(SENSORS, n)], ids=lambda c: "+".join(c) or "nothing")
@pytest.mark.parametrize("left_out", ["missing", "null"])
def test_a_message_only_updates_the_sensors_that_are_in_it(house, sent, left_out):
    house.message(ENV, BEFORE)
    house.now += 10
    house.message(ENV, {key: AFTER[key] if key in sent else None for key in SENSORS if key in sent or left_out == "null"})
    for key, reading in readings(house).items():
        assert reading == ((AFTER[key], "fresh", 0.0) if key in sent else (BEFORE[key], "fresh", 10.0)), key


@pytest.mark.parametrize("sent", SENSORS)
def test_one_sensor_is_enough_and_nothing_is_made_up_for_the_others(house, sent):
    house.message(ENV, {sent: AFTER[sent]})
    for key, reading in readings(house).items():
        assert reading == ((AFTER[key], "fresh", 0.0) if key == sent else (None, "missing", None)), key
    assert {key for key in house.hub.snapshot()["env"] if key != "ts"} == {sent}


@pytest.mark.parametrize("broken", SENSORS)
@pytest.mark.parametrize("bad", BAD, ids=lambda b: str(b)[:12])
def test_an_invalid_value_only_affects_its_own_sensor(house, broken, bad):
    house.message(ENV, {**AFTER, broken: bad})  # it has never had a valid value
    for key, reading in readings(house).items():
        assert reading == ((None, "invalid", None) if key == broken else (AFTER[key], "fresh", 0.0)), key

    house.message(ENV, BEFORE)
    house.now += 10
    house.message(ENV, {**AFTER, broken: bad})
    for key, reading in readings(house).items():
        assert reading == ((BEFORE[key], "invalid", 10.0) if key == broken else (AFTER[key], "fresh", 0.0)), key
    assert [value for _, value in saved(house, broken)] == ([BEFORE[broken]] if broken in SAVED else [])


def test_every_value_can_be_invalid_at_once(house):
    house.message(ENV, BEFORE)
    house.now += 10
    house.message(ENV, dict.fromkeys(SENSORS, "broken"))
    assert readings(house) == {key: (value, "invalid", 10.0) for key, value in BEFORE.items()}
    house.message(ENV, {"humidity": 60})
    assert [status for _, status, _ in readings(house).values()] == ["invalid", "fresh", "invalid", "invalid"]


@pytest.mark.parametrize("key,low,high", [("temp_c", -40, 85), ("humidity", 0, 100), ("iaq", 0, 100), ("pressure_hpa", 300, 1100)])
def test_the_allowed_values_have_not_changed_and_a_real_zero_is_a_reading(house, key, low, high):
    for value in (low, high, *([0] if low <= 0 else [])):
        house.message(ENV, {key: value})
        assert readings(house)[key] == (value, "fresh", 0.0)
    for value in (low - 0.1, high + 0.1):
        house.message(ENV, {key: value})
        assert readings(house)[key][1] == "invalid"


@pytest.mark.parametrize("key", SENSORS)
def test_an_invalid_sensor_stays_invalid_until_it_sends_a_valid_value(house, key):
    """Leaving it out of the next message must not make its old value look fresh again."""
    others = {k: v for k, v in AFTER.items() if k != key}
    house.message(ENV, BEFORE)
    house.now += 5
    house.message(ENV, {**others, key: "broken"})
    for body in (others, {**others, key: None}, {}):
        house.now += 2
        house.message(ENV, body)
        assert readings(house)[key][:2] == (BEFORE[key], "invalid"), body
    house.message(ENV, {key: AFTER[key]})
    assert readings(house)[key] == (AFTER[key], "fresh", 0.0)


# ---- how old each one is ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("silent", ["temp_c", "humidity", "iaq"])
def test_one_sensor_can_be_outdated_while_the_others_are_fresh(house, silent):
    house.message(ENV, BEFORE)
    others = {key: value for key, value in AFTER.items() if key != silent}
    for _ in range(6):
        house.now += 10
        house.message(ENV, others)
        house.message(SOIL, {"plants": [{"id": 1, "moisture_pct": 40}]})
        house.message(FIRE, {"flame": False, "gas_level": 8})
    assert readings(house)[silent] == (BEFORE[silent], "fresh", 60.0)  # the limit itself still counts as fresh
    house.now += 0.1
    assert {key: r[1] for key, r in readings(house).items()} == {key: "stale" if key == silent else "fresh" for key in SENSORS}
    house.now += 119.9
    house.message(ENV, others)
    assert readings(house)[silent] == (BEFORE[silent], "stale", 180.0)
    house.message(ENV, {silent: AFTER[silent]})
    assert readings(house)[silent] == (AFTER[silent], "fresh", 0.0)


def test_the_limit_still_comes_from_the_settings(loop):
    house = House(loop, reading_fresh_seconds=30, reading_fresh_seconds_by_source={"environment": 5})
    house.message(ENV, {"temp_c": 24})
    house.now += 4
    house.message(ENV, {"humidity": 52})
    house.now += 1.5
    assert statuses(house) == ["stale", "fresh"]


def test_a_stored_message_never_looks_fresh_and_never_replaces_a_live_reading(house):
    house.message(ENV, BEFORE, retained=True)
    assert readings(house) == {key: (value, "unknown_time", None) for key, value in BEFORE.items()}
    assert "ts" not in house.hub.snapshot()["env"]
    house.message(ENV, {"temp_c": 25.3})
    assert statuses(house) == ["fresh", "unknown_time"]
    house.now += 5
    house.message(ENV, {"temp_c": 1, "humidity": 2}, retained=True)
    assert [readings(house)["temp_c"], readings(house)["humidity"]] == [(25.3, "fresh", 5.0), (52.0, "unknown_time", None)]


def test_a_stored_message_can_only_fill_in_a_sensor_that_has_sent_nothing(house):
    house.message(ENV, {"temp_c": 25.3, "humidity": "broken"})
    house.message(ENV, {"temp_c": 1, "humidity": 2, "iaq": 3}, retained=True)
    found = readings(house)
    assert (found["temp_c"], found["iaq"]) == ((25.3, "fresh", 0.0), (3, "unknown_time", None))
    assert found["humidity"] == (None, "invalid", None)  # the newer reading was not valid, so the old one is not used
    assert [saved(house, metric) for metric in SAVED] == [[(0, 25.3)], [], []]


def test_a_stored_message_does_not_count_as_new_after_reconnecting(house):
    house.message(ENV, {"temp_c": 24, "humidity": 52})
    house.now += 50
    house.hub.mqtt_down()
    assert statuses(house) == ["disconnected", "disconnected"]
    house.now += 20
    house.hub.mqtt_up()
    house.message(ENV, {"temp_c": 24, "humidity": 52}, retained=True)
    assert statuses(house) == ["stale", "stale"]
    house.message(ENV, {"humidity": 53})
    assert statuses(house) == ["stale", "fresh"]


def test_after_a_restart_each_sensor_is_missing_until_it_sends_something(loop):
    house = House(loop)
    house.message(ENV, BEFORE)
    after = House(loop)
    assert readings(after) == dict.fromkeys(SENSORS, (None, "missing", None))
    after.message(ENV, {"humidity": 60})
    assert statuses(after) == ["missing", "fresh"]


# ---- what is saved ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("sent", [c for n in range(1, 4) for c in itertools.combinations(SAVED, n)], ids="+".join)
def test_only_the_readings_that_arrived_are_saved(house, sent):
    house.message(ENV, BEFORE)
    for at in (20, 40):
        house.now = 1_000_000 + at
        house.message(ENV, {key: AFTER[key] for key in sent})
    for metric in SAVED:
        new = [(20, AFTER[metric]), (40, AFTER[metric])] if metric in sent else []
        assert saved(house, metric) == [(0, BEFORE[metric]), *new], metric
    assert saved(house, "pressure_hpa") == []


@pytest.mark.parametrize("body", [{}, dict.fromkeys(SENSORS), dict.fromkeys(SENSORS, "broken"), {"pressure_hpa": 1000}, {"co2": 400}])
def test_a_message_with_nothing_to_save_saves_nothing(house, body):
    house.message(ENV, BEFORE)
    house.now += 20
    house.message(ENV, body)
    assert [saved(house, metric) for metric in SAVED] == [[(0, BEFORE[metric])] for metric in SAVED]


def test_each_sensor_has_its_own_saving_interval(house):
    for at, body in ((0, {"temp_c": 20}), (5, {"humidity": 50}), (10, {"temp_c": 21, "humidity": 51}), (15, {"temp_c": 22, "humidity": 52}), (16, {"iaq": 0})):
        house.now = 1_000_000 + at
        house.message(ENV, body)
    assert saved(house, "temp_c") == [(0, 20), (10, 21)]
    assert saved(house, "humidity") == [(5, 50), (15, 52)]  # not held back by when the temperature was saved
    assert saved(house, "iaq") == [(16, 0)]  # a real zero


def test_an_invalid_reading_does_not_delay_saving_the_next_valid_one(house):
    house.message(ENV, {"temp_c": 20, "humidity": 50})
    house.now += 10
    house.message(ENV, {"temp_c": 21, "humidity": "wet"})
    house.now += 1
    house.message(ENV, {"temp_c": 22, "humidity": 51})
    assert saved(house, "temp_c") == [(0, 20), (10, 21)]
    assert saved(house, "humidity") == [(0, 50), (11, 51)]


def test_stored_messages_are_never_saved_but_the_next_live_one_is(house):
    house.message(ENV, BEFORE, retained=True)
    assert [saved(house, metric) for metric in SAVED] == [[], [], []]
    house.message(ENV, {"humidity": 60})
    assert [saved(house, metric) for metric in SAVED] == [[], [(0, 60)], []]


def test_a_gap_stays_a_gap_in_the_analytics_and_the_statistics_only_use_real_readings(house):
    """The temperature keeps reporting for 10 minutes. The humidity stops after 3 and comes back after 7."""
    start = house.now = 999_960.0  # the start of a one-minute bucket
    sent = {"temp_c": [], "humidity": []}
    for second in range(0, 600, 10):
        house.now = start + second
        body = {"temp_c": 20 + second / 100}
        if second < 180 or second >= 420:
            body["humidity"] = 40 + second / 10
        house.message(ENV, body)
        for key, value in body.items():
            sent[key].append(value)
    series = {s["metric"]: s for s in analytics.build(house.db, "1h", house.now)["series"]}
    minutes = {metric: [(p["ts"] - start) / 60 for p in series[metric]["points"]] for metric in sent}
    assert minutes == {"temp_c": list(range(10)), "humidity": [0, 1, 2, 7, 8, 9]}
    for metric, values in sent.items():
        stats = series[metric]["stats"]
        assert (stats["count"], stats["min"], stats["max"]) == (len(values), min(values), max(values))
        assert stats["avg"] == pytest.approx(sum(values) / len(values))
        assert [p["count"] for p in series[metric]["points"]] == [6] * len(minutes[metric])
    assert series["iaq"] == {"metric": "iaq", "stats": None, "points": []}


def test_older_history_is_kept_and_the_database_layout_has_not_changed(tmp_path, loop):
    path = str(tmp_path / "old.db")
    old = Database(path)
    for metric, value in (("temp_c", 19.5), ("humidity", 44.0), ("iaq", 70.0)):
        old.add_reading(metric, value, 5.0)
    before = [tuple(row) for row in old._conn.execute("SELECT * FROM readings")]
    layout = [row[0] for row in old._conn.execute("SELECT sql FROM sqlite_master ORDER BY name")]
    old._conn.close()

    house = House(loop)
    house.hub.db = Database(path)
    house.message(ENV, {"humidity": 60})
    rows = [tuple(row) for row in house.hub.db._conn.execute("SELECT * FROM readings")]
    assert rows[:3] == before and [row[1:] for row in rows[3:]] == [(1_000_000.0, "humidity", 60.0)]
    assert [row[0] for row in house.hub.db._conn.execute("SELECT sql FROM sqlite_master ORDER BY name")] == layout
    house.hub.db._conn.close()


# ---- mold: what counts ------------------------------------------------------------------------------------------------

DAMP = {"temp_c": 25, "humidity": 80}
NEEDED = 120  # House uses the normal setting


def mold(house):
    return house.hub.tools.get_environment_status()["mold"]


def alerts(house):
    """Every mold alert, oldest first, as its severity."""
    return [a["severity"] for a in reversed(house.db.alerts(100)) if a["type"] == "mold_risk"]


def send(house, seconds, body=DAMP, step=10):
    """A reading now, and then one every `step` seconds. The server checks the timer every second in between."""
    house.message(ENV, body)
    for second in range(1, seconds + 1):
        house.now += 1
        house.tick()
        if second % step == 0:
            house.message(ENV, body)


def wait(house, seconds, ticks=True):
    for _ in range(seconds if ticks else 0):
        house.now += 1
        house.tick()
    house.now += 0 if ticks else seconds


def test_damp_and_warm_air_for_long_enough_raises_one_alert(house):
    send(house, 119, step=1)
    assert alerts(house) == [] and (mold(house)["status"], mold(house)["measured_seconds"]) == ("building", 119)
    house.now += 0.9
    house.message(ENV, DAMP)
    assert alerts(house) == []
    house.now += 0.1
    house.message(ENV, DAMP)
    assert alerts(house) == ["warning"] and mold(house)["status"] == "risk"
    alert = house.db.alerts(1)[0]
    assert alert["message"] == "Mold risk: humidity 80% and 25 °C for about 2 min. Switch on the fan or open a window."
    assert alert["data"] == {"humidity": 80, "temp_c": 25} and house.sent("home/jarvis/say") == [{"text": alert["message"]}]
    send(house, 1800)
    assert alerts(house) == ["warning"]  # not again while it goes on


@pytest.mark.parametrize("interval", [2, 10, 40, 60])
def test_readings_do_not_have_to_be_frequent_only_fresh(house, interval):
    send(house, NEEDED, step=interval)
    assert alerts(house) == ["warning"]


@pytest.mark.parametrize("hold", [10, 300])
def test_the_time_that_is_needed_comes_from_the_settings(loop, hold):
    house = House(loop, mold_hold_seconds=hold)
    send(house, hold - 1, step=1)
    assert alerts(house) == [] and mold(house)["needed_seconds"] == hold
    send(house, 1, step=1)
    assert alerts(house) == ["warning"]


@pytest.mark.parametrize(
    "temp_c,humidity,risky",
    [(25, 70, True), (20, 80, True), (30, 80, True), (20, 70, True), (25, 69.9, False), (19.9, 80, False), (30.1, 80, False), (0, 100, False), (25, 0, False)],
)
def test_the_conditions_have_not_changed(house, temp_c, humidity, risky):
    send(house, 300, {"temp_c": temp_c, "humidity": humidity})
    assert alerts(house) == (["warning"] if risky else [])
    assert (mold(house)["status"], mold(house)["damp_and_warm"]) == (("risk", True) if risky else ("low", False))


def test_the_two_readings_can_arrive_in_separate_messages(house):
    for second in range(0, NEEDED + 10, 5):
        house.message(ENV, {"temp_c": 25} if second % 10 == 0 else {"humidity": 80})
        # Counting starts when both are known (5 s), and goes up to the older of the two newest readings.
        assert mold(house)["measured_seconds"] == max(0, second - 10)
        house.now += 5
    assert alerts(house) == []
    house.message(ENV, {"temp_c": 25})
    assert alerts(house) == ["warning"]


# ---- mold: what stops the timer -------------------------------------------------------------------------------------------


def test_the_timer_alone_never_raises_an_alert(house):
    send(house, NEEDED - 1, step=1)
    wait(house, 600)
    assert alerts(house) == [] and (mold(house)["status"], mold(house)["measured_seconds"]) == ("unknown", 0)


@pytest.mark.parametrize("hold", [0.5, 10, 59])
def test_one_reading_is_not_a_length_of_time_even_if_little_time_is_needed(loop, hold):
    house = House(loop, mold_hold_seconds=hold)
    house.message(ENV, DAMP)
    wait(house, 59)
    house.message(ENV, {"iaq": 50})
    assert alerts(house) == [] and mold(house)["damp_and_warm"] is True


@pytest.mark.parametrize("still_sent", [{"temp_c": 25}, {"humidity": 80}, {"iaq": 80, "pressure_hpa": 1011}, {}], ids=["temperature", "humidity", "others", "nothing"])
def test_an_outdated_reading_stops_the_timer_whatever_else_arrives(house, still_sent):
    send(house, NEEDED - 10)
    for second in range(1, 601):
        house.now += 1
        house.tick()
        if still_sent:
            house.message(ENV, still_sent)
        house.message(SOIL, {"plants": [{"id": 1, "moisture_pct": 40}]})
        house.message(FIRE, {"flame": False, "gas_level": 8})
        house.message("home/node/plant/status", {"online": True})
        house.message("home/actuator/fan/state", {"on": False})
        if second == 60:
            assert mold(house)["status"] == "building"
    assert house.db.alerts(100) == []
    assert (mold(house)["status"], mold(house)["damp_and_warm"], mold(house)["measured_seconds"]) == ("unknown", None, 0)


@pytest.mark.parametrize("ticks", [True, False], ids=["checked every second", "never checked"])
@pytest.mark.parametrize("silent", [("humidity",), ("temp_c",), ("temp_c", "humidity")], ids="+".join)
def test_after_a_gap_the_time_starts_again(house, silent, ticks):
    """A gap must also be noticed if the server was too busy, or asleep, to check in the meantime."""
    send(house, NEEDED - 20)
    for _ in range(7):
        wait(house, 10, ticks)
        rest = {key: value for key, value in DAMP.items() if key not in silent}
        if rest:
            house.message(ENV, rest)
    send(house, NEEDED - 1)
    assert alerts(house) == []
    assert mold(house)["status"] == "building"
    wait(house, 1, ticks)
    house.message(ENV, DAMP)
    assert alerts(house) == ["warning"]
    assert "for about 2 min" in house.db.alerts(1)[0]["message"]  # not the time before or during the gap


@pytest.mark.parametrize("gap,counted", [(60, 120), (60.1, 0)])
def test_the_freshness_limit_decides_what_a_gap_is(house, gap, counted):
    send(house, 60)
    house.now += gap
    house.message(ENV, DAMP)
    assert mold(house)["measured_seconds"] == counted
    assert alerts(house) == (["warning"] if counted else [])


@pytest.mark.parametrize("ticks", [True, False])
@pytest.mark.parametrize("bad", [{"temp_c": "hot", "humidity": 80}, {"temp_c": 25, "humidity": 900}, {"temp_c": True, "humidity": float("nan")}, {"humidity": -1}])
def test_one_invalid_reading_starts_the_time_again(house, bad, ticks):
    send(house, NEEDED - 1, step=1)
    house.message(ENV, bad)
    assert (mold(house)["status"], mold(house)["measured_seconds"]) == ("unknown", 0)
    wait(house, 1, ticks)
    house.message(ENV, {"iaq": 80})  # this cannot make the old reading reliable again
    assert mold(house)["status"] == "unknown"
    send(house, NEEDED - 1, step=1)
    assert alerts(house) == []
    send(house, 1, step=1)
    assert alerts(house) == ["warning"]


def test_an_invalid_value_from_another_sensor_changes_nothing(house):
    send(house, 60)
    house.message(ENV, {"iaq": "bad", "pressure_hpa": -5})
    send(house, 60)
    assert alerts(house) == ["warning"]


@pytest.mark.parametrize("left_out", [{"temp_c": 25}, {"temp_c": 25, "humidity": None}])
def test_leaving_a_reading_out_only_matters_when_the_last_one_is_outdated(house, left_out):
    send(house, 50)
    house.now += 10
    house.message(ENV, left_out)
    house.now += 10
    send(house, 50)
    assert alerts(house) == ["warning"]


@pytest.mark.parametrize("ticks", [True, False])
@pytest.mark.parametrize("seconds", [0, 5, 200])
def test_losing_the_broker_starts_the_time_again(house, seconds, ticks):
    send(house, NEEDED - 1, step=1)
    house.hub.mqtt_down()
    assert mold(house)["status"] == "unknown"
    wait(house, seconds, ticks)
    house.hub.mqtt_up()
    house.message(ENV, DAMP, retained=True)
    if ticks:
        house.tick()
    assert (mold(house)["status"], mold(house)["damp_and_warm"]) == ("unknown", None)  # nothing new has arrived yet
    house.message(ENV, {"temp_c": 25})
    assert mold(house)["status"] == "unknown"  # the humidity is still from before
    send(house, NEEDED - 1, step=1)
    assert alerts(house) == []
    send(house, 1, step=1)
    assert alerts(house) == ["warning"]


def test_losing_the_sensor_board_starts_the_time_again(house):
    send(house, NEEDED - 1, step=1)
    house.message("home/node/plant/status", {"online": False})
    house.message("home/node/plant/status", {"online": True})  # in the same second, before the next check
    send(house, NEEDED - 1, step=1)
    assert alerts(house) == []
    send(house, 1, step=1)
    assert alerts(house) == ["warning"]


def test_the_other_boards_do_not_matter(house):
    send(house, 60)
    house.message("home/node/door/status", {"online": False})
    send(house, 60)
    assert alerts(house) == ["warning"]


def test_stored_readings_never_start_or_continue_the_timer(house):
    for _ in range(30):
        house.message(ENV, DAMP, retained=True)
        house.now += 10
        house.tick()
    assert alerts(house) == [] and (mold(house)["status"], house.hub.state.mold_since) == ("unknown", None)


def test_a_restart_starts_the_time_again_and_keeps_the_open_alert(loop):
    house = House(loop)
    send(house, NEEDED)
    after = House(loop)
    after.hub.db = after.db = house.db
    after.now = house.now
    send(after, NEEDED - 10)
    assert alerts(after) == ["warning"] and mold(after)["status"] == "building"
    assert house.db.alerts(1)[0]["acknowledged"] is False


# ---- mold: after an alert -----------------------------------------------------------------------------------------------------


def stop_humidity(house):
    send(house, 70, {"temp_c": 25})


def stop_both(house):
    wait(house, 70)


def break_humidity(house):
    house.message(ENV, {"temp_c": 25, "humidity": "broken"})


def lose_broker(house):
    house.hub.mqtt_down()
    wait(house, 5)


def lose_board(house):
    house.message("home/node/plant/status", {"online": False})


@pytest.mark.parametrize("lose", [stop_humidity, stop_both, break_humidity, lose_broker, lose_board])
def test_losing_information_never_ends_a_warning(house, lose):
    send(house, NEEDED)
    lose(house)
    wait(house, 300)
    assert alerts(house) == ["warning"]  # no new one, and nothing that says it is over
    assert house.db.alerts(1, only_open=True) and house.hub.state.mold_risk
    assert (mold(house)["status"], mold(house)["last_known"], mold(house)["measured_seconds"]) == ("unknown", "risk", 0)


def test_after_a_gap_an_earlier_warning_is_not_repeated_but_its_time_starts_again(house):
    send(house, NEEDED)
    wait(house, 300)
    send(house, 10)
    assert (mold(house)["status"], mold(house)["measured_seconds"]) == ("risk", 10)
    send(house, 600)
    assert alerts(house) == ["warning"]


@pytest.mark.parametrize("gap", [0, 300])
@pytest.mark.parametrize("dry", [{"temp_c": 25, "humidity": 60}, {"temp_c": 10, "humidity": 80}])
def test_only_new_valid_readings_of_both_end_a_warning(house, dry, gap):
    send(house, NEEDED)
    wait(house, gap)
    house.message(ENV, dry)
    assert alerts(house) == ["warning", "info"]
    assert house.db.alerts(1)[0]["message"] == "Humidity and temperature are back to safe levels."
    assert (mold(house)["status"], mold(house)["last_known"]) == ("low", "low")
    assert [a["acknowledged"] for a in house.db.alerts(10)] == [False, False]  # only a person can do that
    send(house, 60, dry)
    assert alerts(house) == ["warning", "info"]
    send(house, NEEDED)
    assert alerts(house) == ["warning", "info", "warning"]  # damp again for long enough


@pytest.mark.parametrize("only", [{"temp_c": 5}, {"humidity": 10}, {"temp_c": 5, "humidity": "broken"}, {"temp_c": "broken", "humidity": 10}])
def test_one_good_reading_cannot_say_that_both_are_back_to_safe_levels(house, only):
    send(house, NEEDED)
    wait(house, 61)
    house.message(ENV, only)
    house.tick()
    assert alerts(house) == ["warning"]
    assert (mold(house)["status"], mold(house)["last_known"]) == ("unknown", "risk")


def test_dry_air_starts_the_time_again(house):
    send(house, 100)
    house.message(ENV, {"humidity": 50})
    assert mold(house)["status"] == "low"
    send(house, NEEDED - 1)
    assert alerts(house) == []


# ---- mold: the clock --------------------------------------------------------------------------------------------------------------


def test_a_clock_that_is_moved_forward_does_not_add_time(house):
    send(house, 60)
    house.change_clock(50)
    send(house, 20)
    assert alerts(house) == [] and mold(house)["measured_seconds"] == 80


@pytest.mark.parametrize("change", [3600, 10 * 86400])
def test_moving_the_clock_forward_can_delay_an_alert_but_never_cause_or_lose_one(house, change):
    send(house, NEEDED - 10)
    house.change_clock(change)  # the readings look old until new ones arrive
    house.tick()
    assert (mold(house)["status"], mold(house)["measured_seconds"]) == ("unknown", 0)
    send(house, NEEDED - 1)
    assert alerts(house) == []
    send(house, 10)
    assert alerts(house) == ["warning"]


@pytest.mark.parametrize("change", [-3600, -30, -10 * 86400])
def test_moving_the_clock_back_changes_nothing(house, change):
    send(house, NEEDED - 10)
    house.change_clock(change)
    house.tick()
    assert (mold(house)["status"], mold(house)["measured_seconds"]) == ("building", NEEDED - 10)
    send(house, 9)  # the newest reading is at 110 seconds
    assert alerts(house) == []
    send(house, 10)  # readings at 119 and 129 seconds
    assert alerts(house) == ["warning"]


def test_a_clock_that_is_moved_back_cannot_hide_a_gap(house):
    send(house, 100)
    house.now += 40
    house.change_clock(-40)  # on the normal clock, the last readings look new again
    house.now += 40
    assert statuses(house) == ["stale", "stale"]  # but they are 80 seconds old
    house.message(ENV, DAMP)  # 80 s after the last ones
    assert alerts(house) == [] and mold(house)["measured_seconds"] == 0


def test_a_clock_that_is_moved_back_cannot_end_a_warning_with_an_old_reading(house):
    send(house, NEEDED)
    house.now += 70
    house.change_clock(-65)  # the humidity is 70 s old, but looks 5 s old
    house.message(ENV, {"temp_c": 5})
    house.tick()
    assert alerts(house) == ["warning"] and house.hub.state.mold_risk
    house.message(ENV, {"temp_c": 5, "humidity": 80})
    assert alerts(house) == ["warning", "info"]


def test_the_app_is_told_how_long_it_was_measured_for(house):
    send(house, 50)
    assert house.hub.snapshot()["mold"] == {"risk": False, "building_seconds": 50}
    house.now += 5
    assert house.hub.snapshot()["mold"]["building_seconds"] == 50  # only time between readings counts
    live = house.broadcasts[-1]["live"]["environment"]["mold"]
    assert live == {"status": "building", "last_known": "building", "damp_and_warm": True, "measured_seconds": 50, "needed_seconds": 120}
