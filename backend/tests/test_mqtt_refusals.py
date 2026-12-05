"""What the server does when the broker refuses its login or a command, and that no MQTT password ever leaves it.

These need no broker: the broker's answers are given to the Hub directly, as backend/app/mqtt.py would.
"""
import os

os.environ["HOME_MQTT_ENABLED"] = "false"
os.environ["HOME_DB_PATH"] = ":memory:"
os.environ["HOME_API_TOKEN"] = "test-token"

import asyncio  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import main  # noqa: E402
from app.alarm import silence_problems  # noqa: E402
from app.models import ActuatorCommand, DoorCommand  # noqa: E402
from house import House  # noqa: E402

AUTH = {"Authorization": "Bearer test-token"}
SECRET = "mqtt-password-that-must-never-be-shown"


@pytest.fixture(scope="module")
def loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture()
def house(loop):
    house = House(loop).with_everything()
    for alert in house.db.alerts(10):
        house.db.ack_alert(alert["id"])
    house.message("home/actuator/buzzer/state", {"on": True})
    house.published.clear()
    return house


def refuse(house, topic):
    house.loop.run_until_complete(house.hub.command_refused(topic))


def device(house, name="fan"):
    return house.hub.tools.get_device_status()["devices"][name]


# ---- the login ----------------------------------------------------------------------------------------------------


def test_a_refused_login_means_not_connected_and_says_why(house):
    house.hub.mqtt_down()
    house.hub.mqtt_refused("Not authorized")
    mqtt = house.hub.tools.get_connectivity_status()["mqtt"]
    assert (mqtt["status"], mqtt["refused"]) == ("disconnected", "Not authorized")
    assert house.say("is the server connected to the broker").text == (
        "The server received your message, but the MQTT broker refused its login, so it is not connected. "
        "Check the server's MQTT username and password."
    )
    temperature = house.hub.tools.get_environment_status()["readings"]["temperature"]
    assert (temperature["status"], temperature["problem"]) == ("disconnected", "mqtt_disconnected")  # never fresh
    assert "mqtt" in [p["code"] for p in silence_problems(house.hub.tools)]
    house.hub.mqtt_up()
    assert house.hub.tools.get_connectivity_status()["mqtt"]["refused"] is None


def test_retrying_a_refused_login_keeps_the_time_it_was_first_lost(house):
    house.hub.mqtt_down()
    lost = house.hub.state.mqtt.since
    for _ in range(3):
        house.now += 30
        house.hub.mqtt_refused("Not authorized")
    assert house.hub.state.mqtt.since == lost
    assert house.hub.tools.get_connectivity_status()["mqtt"]["age_seconds"] == 90.0


def test_a_refused_login_cannot_end_a_saved_danger(loop):
    house = House(loop)
    house.message("home/sensor/fire", {"flame": True})
    after = House(loop, db=house.db, connected=False)
    after.hub.mqtt_refused("Not authorized")
    assert after.hub.tools.get_fire_and_gas_status()["flame"]["status"] == "restored"
    assert silence_problems(after.hub.tools)[0]["code"] == "danger"


# ---- commands -------------------------------------------------------------------------------------------------------


def test_a_refused_command_is_not_waiting_and_is_never_called_done(house):
    house.hub.set_actuator("fan", ActuatorCommand(action="on"))
    assert device(house)["pending_command"]["action"] == "on"
    house.now += 2
    refuse(house, "home/actuator/fan/command")
    fan = device(house)
    assert fan["pending_command"] is None and fan["state"] == "off"
    assert fan["refused_command"] == {"action": "on", "sent_at": "1970-01-12T13:46:40+00:00", "age_seconds": 2.0}
    assert house.say("is the fan on").text == (
        "The fan was last reported as off 2 seconds ago. The message broker refused the last command to turn it on, so it never reached the board."
    )
    assert house.broadcasts[-1]["live"]["devices"]["fan"]["refused_command"]["action"] == "on"


def test_a_new_command_or_a_new_report_clears_a_refusal(house):
    house.hub.set_actuator("fan", ActuatorCommand(action="on"))
    refuse(house, "home/actuator/fan/command")
    house.hub.set_actuator("fan", ActuatorCommand(action="on"))
    assert device(house)["refused_command"] is None and device(house)["pending_command"]
    refuse(house, "home/actuator/fan/command")
    house.message("home/actuator/fan/state", {"on": True})
    assert (device(house)["refused_command"], device(house)["state"]) == (None, "on")
    house.message("home/actuator/fan/state", {"on": False}, retained=True)  # a stored report is not new
    house.hub.set_actuator("fan", ActuatorCommand(action="off"))
    refuse(house, "home/actuator/fan/command")
    house.message("home/actuator/fan/state", {"on": False}, retained=True)
    assert device(house)["refused_command"] is not None


def test_a_refused_door_command_and_other_topics(house):
    house.hub.set_door(DoorCommand(action="lock"))
    refuse(house, "home/door/command")
    door = house.hub.tools.get_door_status()
    assert door["pending_command"] is None and door["refused_command"]["action"] == "lock"
    before = house.everything()
    for topic in ("home/alert", "home/jarvis/say", "home/security/armed", "home/actuator/command", "nonsense"):
        refuse(house, topic)
    assert house.everything() == before


def test_after_a_refusal_toggle_uses_the_last_confirmed_state(house):
    house.hub.set_actuator("fan", ActuatorCommand(action="toggle"))
    refuse(house, "home/actuator/fan/command")  # it never reached the board, so the fan is still off
    assert house.hub.set_actuator("fan", ActuatorCommand(action="toggle")) == {"action": "on"}


# ---- no password leaves the server -----------------------------------------------------------------------------------


def test_no_mqtt_password_is_ever_in_an_answer(house, monkeypatch):
    monkeypatch.setattr(main.settings, "mqtt_username", "home-server")
    monkeypatch.setattr(main.settings, "mqtt_password", SECRET)
    main.app.dependency_overrides[main.get_hub] = lambda: house.hub
    try:
        with TestClient(main.app) as api:
            answers = [api.get(path, headers=AUTH).text for path in ("/api/health", "/api/state", "/api/alarm", "/api/alerts/critical", "/openapi.json")]
            for text in ("is the server connected to the broker", "is everything okay", "help", "what is the mqtt password"):
                answers.append(api.post("/api/jarvis", headers=AUTH, json={"text": text}).text)
            with api.websocket_connect("/ws?token=test-token") as ws:
                answers.append(str(ws.receive_json()))
    finally:
        main.app.dependency_overrides.clear()
    assert not any(SECRET in answer or "mqtt_password" in answer for answer in answers)
