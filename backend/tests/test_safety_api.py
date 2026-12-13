"""What the app needs to be honest: silencing the alarm, every open critical alert, and how old the readings are."""
import os

os.environ["HOME_MQTT_ENABLED"] = "false"
os.environ["HOME_DB_PATH"] = ":memory:"
os.environ["HOME_API_TOKEN"] = "test-token"

import asyncio  # noqa: E402
import inspect  # noqa: E402
import json  # noqa: E402
import sqlite3  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import hub as hub_module  # noqa: E402
from app import main  # noqa: E402
from app.db import Database  # noqa: E402
from app.hub import CommandRefused  # noqa: E402
from app.models import ActuatorCommand  # noqa: E402
from house import House  # noqa: E402

AUTH = {"Authorization": "Bearer test-token"}
FIRE, BUZZER = "home/sensor/fire", "home/actuator/buzzer/command"


@pytest.fixture(scope="module")
def loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture()
def house(loop):
    """Everything is reporting, every board is online, and nothing is wrong. The buzzer was last reported as on."""
    house = House(loop).with_everything()
    for alert in house.db.alerts(10):  # one plant is dry
        house.db.ack_alert(alert["id"])
    house.message("home/actuator/buzzer/state", {"on": True})
    house.published.clear()
    return house


@pytest.fixture()
def api(house):
    """The real routes, using the pretend house."""
    main.app.dependency_overrides[main.get_hub] = lambda: house.hub
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def board(house, name, online, **how):
    house.message(f"home/node/{name}/status", {"online": online}, **how)


# ---- when the alarm may be silenced ------------------------------------------------------------------------


def wait(house, seconds):
    house.now += seconds


def reconnect(house):
    house.hub.mqtt_down()
    house.hub.mqtt_up()
    house.published.clear()


def old_danger(house, data):
    house.message(FIRE, data)
    for alert in house.db.alerts(10):
        house.db.ack_alert(alert["id"])
    wait(house, 3600)


def hidden_critical_alert(house):
    house.db.add_alert(house.now, "intrusion", "critical", "Possible intruder", {})
    for n in range(120):
        house.db.add_alert(house.now, "plant_dry", "warning", f"Warning {n}", {})


def forget(house, *keys):
    """As if these had never been reported."""
    for key in keys:
        house.hub.state.reports.pop(key, None)
        house.hub.state.fire.pop(key, None)
        house.hub.state.nodes.pop(key.removeprefix("node/"), None)


def unreadable_alerts(house):
    def fail():
        raise sqlite3.OperationalError("disk I/O error")

    house.hub.tools._open_alerts = fail


# What changes in the safe house, and the reason that must be given.
UNSAFE = {
    "flame": (lambda h: h.message(FIRE, {"flame": True, "gas_level": 8}), "danger"),
    "gas at the limit": (lambda h: h.message(FIRE, {"flame": False, "gas_level": 60}), "danger"),
    "old flame, alert acknowledged": (lambda h: old_danger(h, {"flame": True}), "danger"),
    "old gas, alert acknowledged": (lambda h: old_danger(h, {"gas_level": 99}), "danger"),
    "old flame, then only a normal gas level": (lambda h: (old_danger(h, {"flame": True}), h.message(FIRE, {"gas_level": 5})), "danger"),
    "open critical alert": (lambda h: h.db.add_alert(h.now, "fire", "critical", "Fire", {}), "critical_alert"),
    "two open critical alerts": (lambda h: [h.db.add_alert(h.now, "fire", "critical", "Fire", {}) for _ in range(2)], "critical_alert"),
    "critical alert behind 120 warnings": (hidden_critical_alert, "critical_alert"),
    "alerts cannot be read": (unreadable_alerts, "alerts_unavailable"),
    "stale readings": (lambda h: wait(h, 61), "sensors"),
    "only flame is new": (lambda h: (wait(h, 61), h.message(FIRE, {"flame": False})), "sensors"),
    "only gas is new": (lambda h: (wait(h, 61), h.message(FIRE, {"gas_level": 5})), "sensors"),
    "no flame reading": (lambda h: forget(h, "flame"), "sensors"),
    "no gas reading": (lambda h: forget(h, "gas_level"), "sensors"),
    "invalid flame": (lambda h: h.message(FIRE, {"flame": "no", "gas_level": 5}), "sensors"),
    "invalid gas": (lambda h: h.message(FIRE, {"flame": False, "gas_level": 500}), "sensors"),
    "stored readings only": (
        lambda h: (forget(h, "flame", "gas_level"), h.message(FIRE, {"flame": False, "gas_level": 5}, retained=True)), "sensors",
    ),
    "the clock was set back after the readings got old": (lambda h: (wait(h, 70), h.change_clock(-60)), "sensors"),
    "broker lost": (lambda h: h.hub.mqtt_down(), "mqtt"),
    "reconnected, boards not heard from": (reconnect, "boards"),
    "sensor board offline": (lambda h: board(h, "plant", False), "boards"),
    "alarm board offline": (lambda h: board(h, "door", False), "boards"),
    "sensor board never heard from": (lambda h: forget(h, "node/plant"), "boards"),
    "alarm board never heard from": (lambda h: forget(h, "node/door"), "boards"),
    "offline board that still sends data": (
        lambda h: (board(h, "plant", False), h.message(FIRE, {"flame": False, "gas_level": 5})), "boards",
    ),
}

# Every way to ask for something that stops the buzzer. "On for 0.1 seconds" also stops it: the board turns it off by itself.
WAYS = {
    "jarvis": lambda api: api.post("/api/jarvis", headers=AUTH, json={"text": "silence the alarm"}),
    "silence": lambda api: api.post("/api/alarm/silence", headers=AUTH, json={"confirm": True}),
    "off": lambda api: api.post("/api/actuators/buzzer", headers=AUTH, json={"action": "off"}),
    "toggle": lambda api: api.post("/api/actuators/buzzer", headers=AUTH, json={"action": "toggle"}),
    "timed on": lambda api: api.post("/api/actuators/buzzer", headers=AUTH, json={"action": "on", "seconds": 0.1}),
}


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("problem", UNSAFE)
def test_nothing_can_stop_the_alarm_when_it_is_not_safe(house, api, problem, way):
    change, _ = UNSAFE[problem]
    change(house)
    house.published.clear()
    rows, state = list(house.db._conn.iterdump()), house.hub.snapshot()
    # A live danger has already sounded the alarm by itself (S06), so its "on" may be waiting for the board's answer.
    pending = dict(house.hub.state.pending)
    response = WAYS[way](api)
    assert house.published == [], "something was sent"
    assert response.status_code == {"jarvis": 200, "silence": 409}.get(way, 403), response.text
    if way == "jarvis":
        assert response.json()["ok"] is False and response.json()["reply"].startswith("I have not done anything. ")
    assert house.hub.state.pending == pending  # the refused request left nothing new waiting for an answer
    assert (list(house.db._conn.iterdump()), house.hub.snapshot()) == (rows, state)


@pytest.mark.parametrize("problem", UNSAFE)
def test_every_way_gives_the_same_reason(house, api, problem):
    change, code = UNSAFE[problem]
    change(house)
    status = api.get("/api/alarm", headers=AUTH).json()
    assert status["can_silence"] is False
    assert code in [reason["code"] for reason in status["reasons"]], status
    assert all(reason["message"].endswith(".") for reason in status["reasons"])
    words = " ".join(reason["message"] for reason in status["reasons"])
    refused = WAYS["silence"](api).json()
    assert refused["reasons"] == status["reasons"] and refused["detail"] == words
    assert WAYS["jarvis"](api).json()["reply"] == f"I have not done anything. {words}"
    assert WAYS["off"](api).json()["detail"] == words


@pytest.mark.parametrize("way", WAYS)
def test_the_alarm_can_be_silenced_when_everything_is_confirmed(house, api, way):
    assert api.get("/api/alarm", headers=AUTH).json()["can_silence"] is True
    response = WAYS[way](api)
    assert response.status_code == 200, response.text
    sent = {"action": "on", "seconds": 0.1} if way == "timed on" else {"action": "off"}
    assert house.published == [(BUZZER, sent)]


def test_warnings_and_seen_alerts_do_not_block_silencing(house, api):
    house.db.add_alert(house.now, "plant_dry", "warning", "Dry", {})
    house.db.ack_alert(house.db.add_alert(house.now, "fire", "critical", "Fire", {}))
    assert api.get("/api/alarm", headers=AUTH).json() ["reasons"] == []
    assert WAYS["silence"](api).status_code == 200


def test_turning_the_alarm_on_is_always_allowed(house, api):
    house.message(FIRE, {"flame": True})
    house.published.clear()
    assert api.post("/api/actuators/buzzer", headers=AUTH, json={"action": "on"}).status_code == 200
    house.message("home/actuator/buzzer/state", {"on": False})
    assert api.post("/api/actuators/buzzer", headers=AUTH, json={"action": "toggle"}).status_code == 200
    assert house.sent(BUZZER) == [{"action": "on"}, {"action": "on"}]


def test_other_devices_are_not_affected_by_the_alarm_rules(house, api):
    house.message(FIRE, {"flame": True})
    house.published.clear()
    for action in ("on", "off"):
        assert api.post("/api/actuators/fan", headers=AUTH, json={"action": action}).status_code == 200
    assert house.sent("home/actuator/fan/command") == [{"action": "on"}, {"action": "off"}]


def test_all_the_reasons_are_given_with_the_most_important_first(house, api):
    house.message(FIRE, {"flame": True})  # this also raises a critical alert
    wait(house, 61)
    board(house, "door", False)
    reasons = api.get("/api/alarm", headers=AUTH).json()["reasons"]
    assert [r["code"] for r in reasons] == ["danger", "critical_alert", "sensors", "boards"]
    assert "flame or gas" in reasons[0]["message"] and "press Got it" in reasons[1]["message"]
    assert "flame and gas" in reasons[2]["message"] and "door board" in reasons[3]["message"]


def test_acknowledging_an_alert_does_not_end_a_danger(house, api):
    house.message(FIRE, {"flame": True})
    for alert in house.db.alerts(10):
        assert api.post(f"/api/alerts/{alert['id']}/ack", headers=AUTH).status_code == 200
    assert [r["code"] for r in api.get("/api/alarm", headers=AUTH).json()["reasons"]] == ["danger"]


def test_the_house_is_checked_again_when_the_command_is_sent(house, api):
    assert api.get("/api/alarm", headers=AUTH).json()["can_silence"] is True
    house.message(FIRE, {"flame": True})  # after the app showed that it was possible
    house.published.clear()
    assert WAYS["silence"](api).status_code == 409
    assert house.published == []


def test_nothing_can_change_between_the_check_and_the_command():
    """Messages are handled on the server's loop, so a command checked on that loop cannot be overtaken by one."""
    assert inspect.iscoroutinefunction(main.silence_alarm) and inspect.iscoroutinefunction(main.actuator)
    assert not inspect.iscoroutinefunction(hub_module.Hub.set_actuator)  # it cannot pause halfway


def test_the_check_is_in_the_hub_so_new_code_cannot_forget_it(house):
    house.message(FIRE, {"flame": True})
    house.published.clear()
    for command in (ActuatorCommand(action="off"), ActuatorCommand(action="toggle"), ActuatorCommand(action="on", seconds=5)):
        with pytest.raises(CommandRefused):
            house.hub.set_actuator("buzzer", command)
    assert house.published == []


def test_silencing_needs_the_token_and_a_confirmation(house, api):
    for headers in ({}, {"Authorization": "Bearer wrong"}):
        assert api.get("/api/alarm", headers=headers).status_code == 401
        assert api.get("/api/alerts/critical", headers=headers).status_code == 401
        assert api.post("/api/alarm/silence", headers=headers, json={"confirm": True}).status_code == 401
        assert api.post("/api/actuators/buzzer", headers=headers, json={"action": "off"}).status_code == 401
    for body in ({}, {"confirm": False}, {"confirm": None}, {"confirm": "true"}, {"confirm": 1}, {"confirm": True, "force": True}):
        assert api.post("/api/alarm/silence", headers=AUTH, json=body).status_code == 422, body
    assert house.published == []


# ---- what is said after the command -----------------------------------------------------------------------------


def test_a_sent_command_is_not_a_silent_alarm(house, api):
    answer = WAYS["silence"](api).json()
    assert answer["result"] == "sent" and answer["message"] == "The command was sent, but the alarm has not confirmed it yet."
    assert answer["alarm"]["state"] == "on" and answer["alarm"]["pending_command"]["action"] == "off"
    house.message("home/actuator/buzzer/state", {"on": False})
    alarm = api.get("/api/alarm", headers=AUTH).json()["alarm"]
    assert (alarm["state"], alarm["status"], alarm["pending_command"]) == ("off", "reported", None)


def test_a_command_that_cannot_be_delivered_is_not_called_sent_or_tried_again(house, api):
    house.reachable = False
    response = WAYS["silence"](api)
    assert response.status_code == 503 and "Could not reach the house" in response.json()["detail"]
    assert house.published == [(BUZZER, {"action": "off"})]  # one try
    assert api.get("/api/alarm", headers=AUTH).json()["alarm"]["pending_command"] is None


# ---- every open critical alert ------------------------------------------------------------------------------------


def add(house, count, severity, kind="fire"):
    return [house.db.add_alert(house.now + n, kind, severity, f"{severity} {n}", {"n": n}) for n in range(count)]


def test_there_can_be_no_critical_alerts(api, house):
    add(house, 3, "warning")
    assert api.get("/api/alerts/critical", headers=AUTH).json() == {"total": 0, "alerts": [], "next_before": None}


def test_an_old_critical_alert_is_found_behind_newer_warnings(house, api):
    (old,) = add(house, 1, "critical", "intrusion")
    add(house, 120, "warning")
    assert old not in [a["id"] for a in api.get("/api/alerts?limit=50", headers=AUTH).json()]
    found = api.get("/api/alerts/critical", headers=AUTH).json()
    assert found["total"] == 1 and found["next_before"] is None
    assert found["alerts"] == [a for a in house.db.alerts(200) if a["id"] == old]
    assert api.post(f"/api/alerts/{old}/ack", headers=AUTH).status_code == 200
    assert api.get("/api/alerts/critical", headers=AUTH).json()["total"] == 0


def test_every_critical_alert_is_on_exactly_one_page(house, api):
    ids = []
    for n in range(130):  # mixed with other alerts, and some have been seen
        ids += add(house, 1, "critical")
        add(house, 1, "info")
    for seen in ids[::10]:
        house.db.ack_alert(seen)
    wanted = [i for i in reversed(ids) if i not in ids[::10]]
    found, before, pages = [], None, 0
    while True:
        page = api.get("/api/alerts/critical", headers=AUTH, params={"limit": 50, **({"before": before} if before else {})}).json()
        assert page["total"] == 117
        found += [a["id"] for a in page["alerts"]]
        before, pages = page["next_before"], pages + 1
        if before is None:
            break
        add(house, 1, "warning")  # new alerts must not move the next page
    assert found == wanted and pages == 3


def test_no_critical_alert_is_lost_between_two_pages(house, api):
    """When critical alerts come straight after each other, their ids do too."""
    ids = add(house, 12, "critical")
    found, before = [], None
    for _ in range(6):
        page = api.get("/api/alerts/critical", headers=AUTH, params={"limit": 5, **({"before": before} if before else {})}).json()
        found += [a["id"] for a in page["alerts"]]
        before = page["next_before"]
        if before is None:
            break
    assert found == ids[::-1]


def test_seeing_one_of_several_critical_alerts_is_not_enough(house, api):
    ids = add(house, 3, "critical")
    for left, seen in zip((2, 1, 0), ids):
        assert WAYS["silence"](api).status_code == 409
        house.db.ack_alert(seen)
        reasons = api.get("/api/alarm", headers=AUTH).json()["reasons"]
        assert [r["code"] for r in reasons] == (["critical_alert"] if left else [])
        assert not left or ("There are 2 open critical alerts" if left == 2 else "There is an open critical alert") in reasons[0]["message"]
    assert house.published == []
    assert WAYS["silence"](api).status_code == 200


def test_the_last_full_page_does_not_promise_another(house, api):
    add(house, 50, "critical")
    page = api.get("/api/alerts/critical?limit=50", headers=AUTH).json()
    assert len(page["alerts"]) == 50 and page["next_before"] is None


@pytest.mark.parametrize("query", ["limit=0", "limit=201", "limit=x", "before=0", "before=-1", "before=x"])
def test_page_settings_are_checked(api, query):
    assert api.get(f"/api/alerts/critical?{query}", headers=AUTH).status_code == 422


def test_reading_critical_alerts_changes_nothing_and_does_not_wait_for_saving(house, api, tmp_path):
    add(house, 5, "critical")
    before = house.everything()
    api.get("/api/alerts/critical", headers=AUTH)
    api.get("/api/alarm", headers=AUTH)
    assert house.everything() == before
    db = Database(str(tmp_path / "alerts.db"))
    db.add_alert(1.0, "fire", "critical", "Fire", {})
    pool = ThreadPoolExecutor(1)
    with db._lock:
        total, rows = pool.submit(db.open_critical_alerts, 50, None).result(timeout=5)
    pool.shutdown()
    assert total == len(rows) == 1
    db._conn.close()


def test_acknowledging_tells_every_open_app(house, api):
    (alert,) = add(house, 1, "critical")
    house.broadcasts.clear()
    api.post(f"/api/alerts/{alert}/ack", headers=AUTH)
    assert house.broadcasts == [{"type": "acknowledged", "data": {"id": alert}}]
    house.broadcasts.clear()
    assert api.post("/api/alerts/999999/ack", headers=AUTH).status_code == 404
    assert house.broadcasts == []


# ---- how old the readings are, for the app --------------------------------------------------------------------------


def test_every_state_message_has_the_same_facts_as_the_tools(house):
    house.now += 4
    house.message("home/door/state", {"locked": True})
    message = house.broadcasts[-1]
    tools = house.hub.tools
    assert message["type"] == "state" and message["data"] == house.hub.snapshot()
    assert message["live"] == {
        "environment": tools.get_environment_status(),
        "plants": tools.get_plant_status(),
        "fire_and_gas": tools.get_fire_and_gas_status(),
        "devices": tools.get_device_status()["devices"],
        "door": tools.get_door_status(),
        "connectivity": tools.get_connectivity_status(),
        "heartbeat_seconds": hub_module.HEARTBEAT_SECONDS,
    }
    assert message["live"]["fire_and_gas"]["gas"]["age_seconds"] == 4.0
    assert json.loads(json.dumps(message, allow_nan=False)) == message


def test_the_state_messages_do_not_count_alerts(house):
    """They are sent every second or two, and counting can be slow when there are very many alerts."""
    unreadable_alerts(house)
    house.message("home/door/state", {"locked": True})
    assert house.broadcasts[-1]["type"] == "state"


def test_the_limit_for_the_app_comes_from_the_settings(loop):
    house = House(loop, reading_fresh_seconds=7, reading_fresh_seconds_by_source={"soil": 90}).with_everything()
    live = house.broadcasts[-1]["live"]
    assert live["environment"]["readings"]["temperature"]["fresh_seconds"] == 7
    assert live["fire_and_gas"]["flame"]["fresh_seconds"] == 7
    assert {p["fresh_seconds"] for p in live["plants"]["plants"]} == {90}


def test_a_new_app_gets_the_facts_straight_away():
    with TestClient(main.app) as client, client.websocket_connect("/ws?token=test-token") as ws:
        first = ws.receive_json()
    assert first["live"]["fire_and_gas"]["status"] == "unknown"
    assert first["live"]["connectivity"]["mqtt"]["status"] == "disconnected"


def test_open_apps_are_told_when_the_broker_is_lost_and_when_nothing_happens(house, monkeypatch):
    seconds = [1000.0]
    monkeypatch.setattr(hub_module.time, "monotonic", lambda: seconds[0])

    def tick():
        house.broadcasts.clear()
        house.loop.run_until_complete(house.hub.tick())
        return [m["live"]["connectivity"]["mqtt"]["status"] for m in house.broadcasts]

    house.message("home/door/state", {"locked": True})
    assert tick() == []  # nothing new
    house.hub.mqtt_down()
    assert tick() == ["disconnected"]
    assert tick() == []
    house.hub.mqtt_up()
    assert tick() == ["connected"]
    seconds[0] += hub_module.HEARTBEAT_SECONDS - 1
    assert tick() == []
    seconds[0] += 1
    assert tick() == ["connected"]  # so an app can notice when the messages stop
    assert tick() == []
