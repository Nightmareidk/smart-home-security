"""Stage 2.2.3: flame, gas and soil readings that stay invalid, danger that survives a restart, clock changes, and toggle.

These tests send messages through the real Hub into a real database. Only the clocks are pretend ones.
"""
import os

os.environ["HOME_MQTT_ENABLED"] = "false"
os.environ["HOME_DB_PATH"] = ":memory:"
os.environ["HOME_API_TOKEN"] = "test-token"

import asyncio  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import sqlite3  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import main  # noqa: E402
from app.alarm import silence_problems  # noqa: E402
from app.db import Database  # noqa: E402
from app.models import ActuatorCommand  # noqa: E402
from house import House  # noqa: E402

AUTH = {"Authorization": "Bearer test-token"}
ENV, SOIL, FIRE = "home/env/bathroom", "home/plant/soil", "home/sensor/fire"
FAN, BUZZER = "home/actuator/fan/command", "home/actuator/buzzer/command"
CLEAR = {"flame": False, "gas_level": 8}
# The sensor's name in a message, its name in HouseTools, a valid normal value, a dangerous one, and invalid ones.
FLAME = ("flame", "flame", False, True, ["yes", "true", 1, 0, [], {}, "false"])
GAS = ("gas_level", "gas", 8, 85, [-1, 100.1, "8", True, False, float("nan"), float("inf"), [8], {"v": 8}])
SENSORS = {"flame": FLAME, "gas": GAS}


@pytest.fixture(scope="module")
def loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture()
def house(loop):
    """Every board is online, and every sensor and device has reported. Nothing is dangerous."""
    house = House(loop).with_everything()
    for alert in house.db.alerts(10):  # one plant is dry
        house.db.ack_alert(alert["id"])
    house.message("home/actuator/buzzer/state", {"on": True})
    house.published.clear()
    return house


@pytest.fixture()
def api(house):
    main.app.dependency_overrides[main.get_hub] = lambda: house.hub
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def fire(house):
    return house.hub.tools.get_fire_and_gas_status()


def statuses(house):
    found = fire(house)
    return found["flame"]["status"], found["gas"]["status"]


def problems(house):
    return [problem["code"] for problem in silence_problems(house.hub.tools)]


def restart(house, **settings):
    """A new server on the same database, at the same time. Nothing that was only in memory is kept."""
    after = House(house.loop, db=house.db, **settings)
    after.now = house.now
    return after


def seen(house):
    for alert in house.db.alerts(100, only_open=True):
        house.db.ack_alert(alert["id"])


# ---- flame and gas: an invalid reading stays invalid -------------------------------------------------------


def bad_values():
    for name, (key, _, _, _, bad) in SENSORS.items():
        for value in bad:
            yield pytest.param(name, value, id=f"{name}-{value!r}"[:30])


@pytest.mark.parametrize("name,bad", list(bad_values()))
def test_an_invalid_flame_or_gas_reading_stays_invalid_until_that_sensor_sends_a_valid_one(house, name, bad):
    key, _, normal, _, _ = SENSORS[name]
    other = "gas" if name == "flame" else "flame"
    other_key, _, other_normal, _, _ = SENSORS[other]
    house.message(FIRE, {key: bad, other_key: other_normal})
    found = fire(house)
    assert (found[name]["status"], found[other]["status"]) == ("invalid", "fresh")
    assert found[name]["value"] == normal  # the last valid value is kept, but not used as current
    for body in ({other_key: other_normal}, {other_key: other_normal, key: None}, {}):
        house.now += 2
        house.message(FIRE, body)
        assert fire(house)[name]["status"] == "invalid", body
        assert "sensors" in problems(house)
    house.message(FIRE, {key: normal}, retained=True)  # a stored message is not a new reading
    house.hub.mqtt_down()
    house.hub.mqtt_up()
    for board in ("plant", "door"):
        house.message(f"home/node/{board}/status", {"online": True})
    house.message(FIRE, {other_key: other_normal})
    assert fire(house)[name]["status"] == "invalid"
    house.message(FIRE, {key: normal})
    assert statuses(house) == ("fresh", "fresh") and problems(house) == []


@pytest.mark.parametrize("name", SENSORS)
def test_an_invalid_sensor_cannot_be_used_to_silence_the_alarm_by_any_way(house, api, name):
    key, _, normal, _, bad = SENSORS[name]
    other_key = "gas_level" if name == "flame" else "flame"
    house.message(FIRE, {key: bad[0], other_key: SENSORS["gas" if name == "flame" else "flame"][2]})
    house.message(FIRE, {other_key: SENSORS["gas" if name == "flame" else "flame"][2]})
    house.published.clear()
    assert api.post("/api/alarm/silence", headers=AUTH, json={"confirm": True}).status_code == 409
    assert api.post("/api/actuators/buzzer", headers=AUTH, json={"action": "off"}).status_code == 403
    assert api.post("/api/actuators/buzzer", headers=AUTH, json={"action": "on", "seconds": 0.1}).status_code == 403
    assert api.post("/api/jarvis", headers=AUTH, json={"text": "silence the alarm"}).json()["ok"] is False
    assert house.published == []


@pytest.mark.parametrize("name", SENSORS)
def test_a_stored_message_cannot_replace_an_invalid_reading_even_with_no_earlier_value(loop, name):
    key, _, normal, danger, bad = SENSORS[name]
    house = House(loop)
    house.message(FIRE, {key: bad[0]})
    for value in (normal, danger):
        house.message(FIRE, {key: value}, retained=True)
        found = fire(house)[name]
        assert (found["status"], found["value"]) == ("invalid", None)
    house.message(FIRE, {key: normal})
    assert fire(house)[name]["status"] == "fresh"


def test_missing_and_null_fields_are_not_invalid(house):
    for body in ({"flame": None, "gas_level": 9}, {"gas_level": 9}, {"flame": False}, {"flame": False, "gas_level": None}):
        house.message(FIRE, body)
        assert "invalid" not in statuses(house), body


def test_an_empty_or_fully_invalid_message_changes_no_value(house):
    house.message(FIRE, {"flame": True, "gas_level": 70})
    for body in ({}, {"flame": "x", "gas_level": "y"}, {"something": 1}):
        house.message(FIRE, body)
        assert (fire(house)["flame"]["value"], fire(house)["gas"]["value"]) == (True, 70)
        assert fire(house)["status"] in ("danger", "last_known_danger")


def test_a_repeated_message_is_just_a_new_reading(house):
    for _ in range(3):
        house.message(FIRE, {"flame": True, "gas_level": 8})
    assert statuses(house) == ("fresh", "fresh") and fire(house)["status"] == "danger"


# ---- flame and gas: danger is kept separately ----------------------------------------------------------------


def test_a_flame_stays_a_danger_while_the_gas_keeps_reporting_normally(house):
    house.message(FIRE, {"flame": True, "gas_level": 8})
    for _ in range(12):
        house.now += 10
        house.message(FIRE, {"gas_level": 8})
    found = fire(house)
    assert (found["status"], found["flame"]["status"], found["flame"]["danger"]) == ("last_known_danger", "stale", True)
    assert (found["gas"]["status"], found["gas"]["danger"]) == ("fresh", False)
    assert problems(house)[0] == "danger"
    reply = house.say("is there a fire").text
    assert reply.startswith("Warning: the last flame reading showed danger") and "safe" not in reply.split("Check the house")[0]


@pytest.mark.parametrize(
    "event",
    [
        lambda h: h.message(FIRE, {"flame": "broken"}),
        lambda h: h.message(FIRE, {"flame": False}, retained=True),
        lambda h: h.message(FIRE, {"gas_level": 5}),
        lambda h: (h.hub.mqtt_down(), h.hub.mqtt_up()),
        lambda h: h.message("home/node/plant/status", {"online": False}),
        lambda h: seen(h),
        lambda h: setattr(h, "now", h.now + 7200),
    ],
    ids=["invalid", "retained no flame", "gas only", "reconnect", "board offline", "alert seen", "two hours"],
)
def test_only_a_new_valid_reading_from_the_same_sensor_ends_its_danger(house, event):
    house.message(FIRE, {"flame": True, "gas_level": 90})
    event(house)
    found = fire(house)
    assert found["flame"]["danger"] is True and found["status"] in ("danger", "last_known_danger")
    assert "danger" in problems(house)


def test_two_dangers_end_separately(house):
    house.message(FIRE, {"flame": True, "gas_level": 90})
    house.message(FIRE, {"flame": False})
    found = fire(house)
    assert (found["flame"]["danger"], found["gas"]["danger"], found["status"]) == (False, True, "danger")
    house.message(FIRE, {"gas_level": 10})
    assert fire(house)["status"] == "no_danger_detected"


def test_seeing_an_alert_does_not_end_a_danger_and_unseen_alerts_stay(house):
    house.message(FIRE, {"flame": True})
    assert "critical_alert" in problems(house)
    seen(house)
    assert problems(house) == ["danger"]
    house.message(FIRE, {"flame": False})
    assert problems(house) == []


# ---- danger is saved, and survives a restart ---------------------------------------------------------------------


def saved(house, name):
    raw = house.db.get_setting(f"danger.{name}")
    return json.loads(raw) if raw else None


def count_writes(house):
    """Each save, as the names it saved together."""
    writes = []
    real = house.db.set_settings
    house.db.set_settings = lambda values: (writes.append(sorted(values)), real(values))[1]
    return writes


@pytest.mark.parametrize("data,dangers", [({"flame": True}, ["flame"]), ({"gas_level": 85}, ["gas"]), ({"flame": True, "gas_level": 85}, ["flame", "gas"])])
def test_a_danger_is_saved_straight_away_and_is_restored_after_a_restart(house, data, dangers):
    house.message(FIRE, data)
    for name in dangers:
        assert saved(house, name) == {"danger": True, "value": data[SENSORS[name][0]], "at": house.now}
    after = restart(house)
    found = fire(after)
    for name in ("flame", "gas"):
        if name in dangers:
            assert (found[name]["status"], found[name]["danger"], found[name]["value"]) == ("restored", True, data[SENSORS[name][0]])
            assert found[name]["last_updated"] is not None
        else:
            assert (found[name]["status"], found[name]["value"]) == ("missing", None)
    assert found["status"] == "last_known_danger"
    assert problems(after)[0] == "danger"
    assert after.hub.snapshot()["fire"] == {SENSORS[name][0]: data[SENSORS[name][0]] for name in dangers}


def test_saving_is_only_for_changes_and_is_not_held_back_by_the_history_interval(loop):
    house = House(loop, reading_store_interval=3600).with_everything()
    writes = count_writes(house)
    for gas in (8, 9, 10, 60, 70, 99, 59.9, 30, 8):
        house.now += 1
        house.message(FIRE, {"flame": False, "gas_level": gas})
    assert writes == [["danger.gas"], ["danger.gas"]]  # when it started, and when it ended
    assert saved(house, "gas")["danger"] is False


def test_a_restored_danger_is_never_fresh_and_a_stored_message_cannot_end_it(house):
    house.message(FIRE, {"flame": True, "gas_level": 8})
    after = restart(house)
    after.hub.mqtt_up()
    for board in ("plant", "door"):
        after.message(f"home/node/{board}/status", {"online": True})
    after.message(FIRE, CLEAR, retained=True)
    found = fire(after)
    assert (found["flame"]["status"], found["flame"]["value"]) == ("restored", True)
    assert found["gas"]["status"] == "unknown_time"  # the stored gas reading fills the gap, but its time is unknown
    assert problems(after)[:1] == ["danger"]


def test_after_a_restart_a_new_live_reading_ends_only_its_own_danger(house):
    house.message(FIRE, {"flame": True, "gas_level": 90})
    after = restart(house)
    after.message(FIRE, {"flame": False})
    found = fire(after)
    assert (found["flame"]["status"], found["flame"]["danger"]) == ("fresh", False)
    assert (found["gas"]["status"], found["gas"]["danger"]) == ("restored", True)
    assert saved(after, "flame")["danger"] is False and saved(after, "gas")["danger"] is True
    again = restart(after)
    assert (fire(again)["flame"]["status"], fire(again)["gas"]["status"]) == ("missing", "restored")


def test_repeated_restarts_keep_the_danger_and_the_alerts(house):
    house.message(FIRE, {"gas_level": 85})
    alerts = house.db.alerts(10, only_open=True)
    for _ in range(3):
        house = restart(house)
        house.now += 3600
    assert fire(house)["gas"]["status"] == "restored" and house.db.alerts(10, only_open=True) == alerts
    assert problems(house)[:2] == ["danger", "critical_alert"]


def test_a_restart_with_a_real_file_and_the_history_kept(tmp_path, loop):
    path = str(tmp_path / "demo-restart.db")
    house = House(loop, db=Database(path)).with_everything()
    house.message(FIRE, {"flame": True})
    history = [tuple(row) for row in house.db._conn.execute("SELECT * FROM readings")]
    house.db._conn.close()
    after = House(loop, db=Database(path))
    assert fire(after)["flame"]["status"] == "restored"
    assert [tuple(row) for row in after.db._conn.execute("SELECT * FROM readings")] == history and history
    after.db._conn.close()


# ---- saving or loading can fail -------------------------------------------------------------------------------------


def break_saving(house, broken=True):
    real = Database.set_settings

    def set_settings(values):
        if broken and any(key.startswith("danger.") for key in values):
            raise sqlite3.OperationalError("disk I/O error")
        return real(house.db, values)

    house.db.set_settings = set_settings


def test_both_dangers_from_one_message_are_saved_together_or_not_at_all(house):
    writes = count_writes(house)
    house.message(FIRE, {"flame": True, "gas_level": 85})
    assert writes == [["danger.flame", "danger.gas"]]  # one save, so a crash cannot keep only one of them
    house.message(FIRE, {"flame": False, "gas_level": 8})
    assert [saved(house, name)["danger"] for name in ("flame", "gas")] == [False, False]


def test_a_save_that_fails_halfway_changes_nothing(house):
    house.db.set_settings({"danger.flame": json.dumps({"danger": True, "value": True, "at": 1.0})})
    with pytest.raises(sqlite3.Error):
        house.db.set_settings({"danger.flame": json.dumps({"danger": False}), "danger.gas": object()})  # the second one fails
    assert saved(house, "flame") == {"danger": True, "value": True, "at": 1.0} and saved(house, "gas") is None
    house.db.set_setting("still", "works")


def test_if_a_danger_cannot_be_saved_it_is_still_a_danger_and_silencing_is_refused(house, caplog):
    break_saving(house)
    with caplog.at_level(logging.ERROR):
        house.message(FIRE, {"flame": True})
    assert "could not save" in caplog.text.lower() and "test-token" not in caplog.text
    assert fire(house)["flame"]["danger"] is True
    house.message(FIRE, {"flame": False})
    assert "storage" in problems(house)
    reply = house.say("silence the alarm")
    assert reply.ok is False and "could not" in reply.text
    break_saving(house, broken=False)
    house.message(FIRE, CLEAR)  # both sensors, live, and saved
    seen(house)
    assert problems(house) == [] and saved(house, "flame")["danger"] is False


def test_a_failed_save_never_lets_a_restart_forget_a_danger(house):
    house.message(FIRE, {"flame": True})
    break_saving(house)
    house.message(FIRE, {"flame": False})  # this could not be saved
    assert saved(house, "flame")["danger"] is True
    assert fire(restart(house))["flame"]["status"] == "restored"


@pytest.mark.parametrize("broken", ["error", "nonsense", "wrong type"])
def test_if_the_saved_danger_cannot_be_read_nothing_can_be_silenced_until_both_sensors_report(house, broken):
    if broken == "error":
        house.db.get_setting = lambda key, default=None: (_ for _ in ()).throw(sqlite3.DatabaseError("file is not a database")) if key.startswith("danger.") else Database.get_setting(house.db, key, default)
    else:
        house.db.set_setting("danger.flame", "{not json" if broken == "nonsense" else json.dumps({"danger": True, "value": "yes", "at": 1}))
    after = restart(house)
    if broken == "error":
        del house.db.get_setting  # loading failed at the start, and works again now
    after.message(FIRE, {"gas_level": 8})
    for board in ("plant", "door"):
        after.message(f"home/node/{board}/status", {"online": True})
    assert "storage" in problems(after)
    after.message(FIRE, {"flame": False})
    # Saving works, so both new readings are now saved, and what was there before no longer matters.
    assert "storage" not in problems(after) and saved(after, "flame")["danger"] is False


# ---- clocks ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("back", [10, 40, 69, 3600])
def test_moving_the_clock_back_never_makes_an_old_reading_fresh(house, back):
    house.message(FIRE, CLEAR)
    house.message(ENV, {"temp_c": 24, "humidity": 50})
    house.message(SOIL, {"plants": [{"id": 1, "moisture_pct": 40}]})
    house.now += 70
    house.change_clock(-back)
    env = house.hub.tools.get_environment_status()["readings"]
    plant = house.hub.tools.get_plant_status()["plants"][0]
    assert [statuses(house), env["temperature"]["status"], plant["status"]] == [("stale", "stale"), "stale", "stale"]
    assert fire(house)["flame"]["age_seconds"] == 70.0
    assert "sensors" in problems(house)


def test_moving_the_clock_back_does_not_make_a_new_reading_unknown(house):
    house.message(FIRE, CLEAR)
    house.now += 5
    house.change_clock(-3600)
    assert statuses(house) == ("fresh", "fresh") and fire(house)["flame"]["age_seconds"] == 5.0


def test_moving_the_clock_forward_makes_a_reading_old_until_the_next_one(house):
    house.message(FIRE, CLEAR)
    house.change_clock(3600)
    assert statuses(house) == ("stale", "stale")
    house.message(FIRE, CLEAR)
    assert statuses(house) == ("fresh", "fresh")


@pytest.mark.parametrize("age,status", [(60, "fresh"), (60.01, "stale")])
def test_the_limit_is_the_same_on_both_clocks(house, age, status):
    house.message(FIRE, CLEAR)
    house.now += age
    assert statuses(house) == (status, status)
    house.change_clock(-30)
    assert statuses(house) == (status, status)


def test_an_invalid_reading_stays_invalid_whatever_the_clock_does(house):
    house.message(FIRE, {"flame": "x", "gas_level": 8})
    for change in (-3600, 7200):
        house.change_clock(change)
        assert fire(house)["flame"]["status"] == "invalid"


def test_the_clock_cannot_change_during_the_check_at_the_command(house, api):
    house.message(FIRE, CLEAR)
    house.now += 70
    house.change_clock(-60)  # just before the request: the readings look 10 s old on the normal clock
    house.published.clear()
    assert api.post("/api/alarm/silence", headers=AUTH, json={"confirm": True}).status_code == 409
    assert house.published == []


def test_history_keeps_being_saved_after_the_clock_is_moved_back(loop):
    house = House(loop)
    house.message(ENV, {"temp_c": 20})
    house.change_clock(-3600)
    for step in range(1, 4):
        house.now += 10
        house.message(ENV, {"temp_c": 20 + step})
    rows = list(house.db._conn.execute("SELECT ts, value FROM readings WHERE metric = 'temp_c' ORDER BY id"))
    assert [tuple(row) for row in rows] == [(1_000_000, 20), (996_410, 21), (996_420, 22), (996_430, 23)]  # the normal clock's times


def test_a_waiting_command_counts_its_age_on_the_steady_clock(house):
    house.say("turn on the fan")
    house.now += 5
    house.change_clock(-3600)
    waiting = house.hub.tools.get_device_status()["devices"]["fan"]["pending_command"]
    assert waiting["age_seconds"] == 5.0


# ---- toggle --------------------------------------------------------------------------------------------------------


def toggle(api, name="fan"):
    return api.post(f"/api/actuators/{name}", headers=AUTH, json={"action": "toggle"})


@pytest.mark.parametrize("was,sent", [(False, "on"), (True, "off")])
def test_a_confirmed_state_can_be_toggled(house, api, was, sent):
    house.message("home/actuator/fan/state", {"on": was})
    response = toggle(api)
    assert response.status_code == 200 and response.json() == {"action": sent}
    assert house.sent(FAN) == [{"action": sent}]
    assert house.hub.snapshot()["actuators"]["fan"] is was  # sent is not the same as done


UNCONFIRMED = {
    "never reported": (lambda h: None, "has not reported"),
    "stored by the broker": (lambda h: h.message("home/actuator/growlight/state", {"on": False}, retained=True), "stored"),
    "reconnected": (lambda h: (h.hub.mqtt_down(), h.hub.mqtt_up(), h.published.clear()), "reconnected"),
    "board offline": (lambda h: h.message("home/node/plant/status", {"online": False}), "plant board is offline"),
    "invalid report": (lambda h: h.message("home/actuator/growlight/state", {"on": "yes"}), "not valid"),
    "waiting for a report": (lambda h: h.hub.set_actuator("growlight", ActuatorCommand(action="on")), "not been confirmed"),
}


@pytest.mark.parametrize("case", UNCONFIRMED)
def test_an_unconfirmed_state_is_never_toggled_but_on_and_off_still_work(house, api, case):
    if case != "never reported":
        house.message("home/actuator/growlight/state", {"on": False})
    change, why = UNCONFIRMED[case]
    change(house)
    house.published.clear()
    before = house.hub.snapshot()
    response = toggle(api, "growlight")
    assert response.status_code == 403 and why in response.json()["detail"], response.text
    reply = house.say("toggle the grow light")
    assert reply.ok is False and reply.text.startswith("I cannot toggle the grow light because its current state is not confirmed")
    assert reply.text.endswith('I have not done anything. Say "turn on the grow light" or "turn off the grow light" instead.')
    assert house.published == [] and house.hub.snapshot() == before
    for action in ("on", "off"):
        assert api.post("/api/actuators/growlight", headers=AUTH, json={"action": action}).status_code == 200
    assert house.sent("home/actuator/growlight/command") == [{"action": "on"}, {"action": "off"}]


def test_a_broker_that_is_down_is_a_reason_not_to_toggle(house, api):
    house.hub.mqtt_down()
    assert toggle(api).status_code == 403 and house.published == []


def test_a_failed_delivery_is_not_waiting_so_a_later_toggle_can_use_the_state(house, api):
    house.reachable = False
    assert toggle(api).status_code == 503
    assert house.hub.tools.get_device_status()["devices"]["fan"]["pending_command"] is None
    house.reachable = True
    assert toggle(api).status_code == 200 and house.sent(FAN)[-1] == {"action": "on"}


def test_quick_toggles_send_one_command_until_the_board_reports(house, api):
    assert [toggle(api).status_code for _ in range(5)] == [200, 403, 403, 403, 403]
    house.message("home/actuator/fan/state", {"on": True})
    assert toggle(api).status_code == 200
    assert house.sent(FAN) == [{"action": "on"}, {"action": "off"}]


def test_toggles_at_the_same_time_send_one_command(house, api):
    with ThreadPoolExecutor(8) as pool:
        codes = sorted(pool.map(lambda _: toggle(api).status_code, range(8)))
    assert codes == [200] + [403] * 7 and house.sent(FAN) == [{"action": "on"}]


def test_after_a_restart_nothing_is_toggled_until_the_board_reports_again(house):
    after = restart(house)
    after.message("home/actuator/fan/state", {"on": False}, retained=True)
    after.published.clear()
    assert after.say("toggle the fan").ok is False and after.published == []
    after.message("home/actuator/fan/state", {"on": False})
    assert after.say("toggle the fan").text == "I sent the command to turn on the fan. It is not confirmed yet."


def test_jarvis_and_the_api_make_the_same_toggle_decision(house, api):
    reply = house.say("toggle the fan")
    assert reply.ok and reply.text == "I sent the command to turn on the fan. It is not confirmed yet."
    assert toggle(api).status_code == 403  # JARVIS's command is still waiting
    assert house.sent(FAN) == [{"action": "on"}]


def test_toggling_the_alarm_still_needs_every_safety_check(house, api):
    house.message(FIRE, {"flame": True})
    seen(house)
    house.published.clear()
    assert toggle(api, "buzzer").status_code == 403  # on, so toggling would silence it
    house.message(FIRE, {"flame": False})
    house.hub.set_actuator("buzzer", ActuatorCommand(action="on"))
    house.published.clear()
    response = toggle(api, "buzzer")
    assert response.status_code == 403 and "not been confirmed" in response.json()["detail"]
    house.message("home/actuator/buzzer/state", {"on": True})
    assert toggle(api, "buzzer").status_code == 200 and house.sent(BUZZER) == [{"action": "off"}]


# ---- soil ----------------------------------------------------------------------------------------------------------


def plant(house, number):
    return next(p for p in house.hub.tools.get_plant_status()["plants"] if p["plant"] == number)


@pytest.mark.parametrize("bad", [{"id": 1, "moisture_pct": 101}, {"id": 1, "moisture_pct": "wet"}, {"id": 1, "moisture_pct": float("nan")}, {"id": 1, "moisture_pct": True}])
@pytest.mark.parametrize(
    "then",
    [{"plants": [{"id": 2, "moisture_pct": 50}]}, {"plants": [{"id": 1}, {"id": 2, "moisture_pct": 50}]}, {"plants": [{"id": 1, "moisture_pct": None}]}, {"plants": []}],
    ids=["other plant only", "no value", "null", "empty list"],
)
def test_an_invalid_plant_stays_invalid_until_it_sends_a_valid_value(house, bad, then):
    house.now += 10
    house.message(SOIL, {"plants": [{"id": 1, "moisture_pct": 10}, {"id": 2, "moisture_pct": 48}]})
    seen(house)
    before, history = plant(house, 1)["last_updated"], house.db.readings("soil_1", 10)
    assert history[-1]["value"] == 10
    house.now += 20
    house.message(SOIL, {"plants": [bad, {"id": 2, "moisture_pct": 49}]})
    house.now += 20
    house.message(SOIL, then)
    found = plant(house, 1)
    assert (found["status"], found["value"], found["last_updated"]) == ("invalid", 10, before)
    assert house.db.readings("soil_1", 10) == history  # no new history
    assert house.db.alerts(10, only_open=True) == []  # no new dry alert from the old value
    house.message(SOIL, {"plants": [{"id": 1, "moisture_pct": 0}]})  # a real zero
    assert (plant(house, 1)["status"], plant(house, 1)["value"]) == ("fresh", 0)


def test_a_broken_soil_message_makes_every_plant_invalid_until_each_reports(house):
    house.message(SOIL, {"plants": "broken"})
    house.message(SOIL, {"plants": [{"id": 2, "moisture_pct": 50}]})
    assert (plant(house, 1)["status"], plant(house, 2)["status"]) == ("invalid", "fresh")
    house.message(SOIL, {"plants": [{"id": 1, "moisture_pct": 12}]}, retained=True)
    assert plant(house, 1)["status"] == "invalid"
    assert "The newest soil moisture reading for plant 1 was not valid." in house.say("how are the plants").text


# ---- JARVIS ---------------------------------------------------------------------------------------------------------


def test_jarvis_on_a_danger_saved_before_a_restart(house):
    house.message(FIRE, {"flame": True, "gas_level": 8})
    after = restart(house)
    reply = after.say("is there a fire").text
    assert reply.startswith("Warning: the last flame reading showed danger") and "before the server restarted" in reply
    assert "I cannot confirm it now, but treat it as a real danger until a new reading shows otherwise." in reply


def test_jarvis_on_the_gas_while_the_flame_cannot_be_checked(house):
    house.message(FIRE, {"flame": "broken", "gas_level": 8})
    reply = house.say("is the gas level normal").text
    assert reply.startswith("The gas level is 8 out of 100, which is below the limit of 60")
    assert "I have no reliable flame reading, so I cannot tell you if there is a fire." in reply
