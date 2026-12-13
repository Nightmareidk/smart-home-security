"""S06: the alarm sounds by itself, and the silence rules still decide when it may stop.

The buzzer on the door board is the house alarm (component list: "Alarm for intruders, fire and mold risk"). Every
critical alert from a live message sounds it for up to ALARM_SECONDS; a new mold-risk warning gives a short beep when
nothing louder can be sounding. A message the broker had stored, an old reading or a restart never sounds anything.
"""
import asyncio

import pytest

from app.alarm import ALARM_SECONDS, WARNING_BEEP_SECONDS
from app.hub import SilenceRefused
from app.models import ActuatorCommand
from house import House

FIRE, ENV, BUZZER, BUZZER_STATE = "home/sensor/fire", "home/env/bathroom", "home/actuator/buzzer/command", "home/actuator/buzzer/state"
CAMERA, ACCESS = "home/camera/event", "home/door/access"
ALARM = {"action": "on", "seconds": ALARM_SECONDS}
BEEP = {"action": "on", "seconds": WARNING_BEEP_SECONDS}


@pytest.fixture(scope="module")
def loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


def quiet_house(loop, **how) -> House:
    """Every board online, every sensor fresh and safe, the buzzer reported off, no open alert, nothing sent yet."""
    house = House(loop, mold_hold_seconds=10, **how).with_everything()
    ack_all(house)
    house.published.clear()
    return house


@pytest.fixture()
def house(loop):
    return quiet_house(loop)


@pytest.fixture()
def armed(loop):
    return quiet_house(loop, armed=True)


def ack_all(house):
    for alert in house.db.alerts(100):
        house.db.ack_alert(alert["id"])


def alert_types(house):
    """The open alerts, newest first."""
    return [(a["type"], a["severity"]) for a in house.db.alerts(100) if not a["acknowledged"]]


def wait(house, seconds):
    house.now += seconds


def damp_and_warm_for(house, seconds):
    """Live climate readings every 5 seconds, damp and warm enough for mold."""
    for _ in range(int(seconds // 5) + 1):
        house.message(ENV, {"temp_c": 24.0, "humidity": 80.0})
        wait(house, 5)


def silence(house):
    house.hub.set_actuator("buzzer", ActuatorCommand(action="off"))


# ---- what sounds the alarm ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("reading", [{"flame": True, "gas_level": 8}, {"flame": False, "gas_level": 85}])
def test_a_live_flame_or_gas_danger_sounds_the_alarm(house, reading):
    house.message(FIRE, reading)
    assert ("fire", "critical") in alert_types(house)
    assert house.sent(BUZZER) == [ALARM]
    assert house.sent("home/jarvis/say")  # JARVIS still says it out loud
    # The app sees that the command has not been confirmed yet; the board's report confirms it.
    assert house.hub.tools.get_device_status()["devices"]["buzzer"]["pending_command"]["action"] == "on"


@pytest.mark.parametrize("kind", ["fire", "smoke"])
def test_fire_or_smoke_seen_by_the_camera_sounds_the_alarm(house, kind):
    house.message(CAMERA, {"type": kind, "confidence": 0.9})
    assert house.sent(BUZZER) == [ALARM]


def test_an_unknown_person_sounds_the_alarm_only_while_armed(house, armed):
    house.message(CAMERA, {"type": "person", "confidence": 0.95})
    assert alert_types(house)[0] == ("unknown_person", "info") and house.sent(BUZZER) == []
    armed.message(CAMERA, {"type": "person", "confidence": 0.95})
    assert alert_types(armed)[0] == ("intrusion", "critical") and armed.sent(BUZZER) == [ALARM]


def test_failed_door_attempts_sound_the_alarm_only_while_armed(house, armed):
    for h in (house, armed):
        for _ in range(3):
            h.message(ACCESS, {"method": "keypad", "success": False})
    assert alert_types(house)[0] == ("door_failed_attempts", "warning") and house.sent(BUZZER) == []
    assert alert_types(armed)[0] == ("door_failed_attempts", "critical") and armed.sent(BUZZER) == [ALARM]


def test_a_mold_risk_gives_one_short_beep(house):
    damp_and_warm_for(house, 20)
    assert ("mold_risk", "warning") in alert_types(house)
    assert house.sent(BUZZER) == [BEEP]
    damp_and_warm_for(house, 60)  # still damp: one warning per spell, so no new beep
    assert house.sent(BUZZER) == [BEEP]
    house.message(ENV, {"temp_c": 24.0, "humidity": 50.0})  # "back to safe levels" is not a reason to beep
    assert house.sent(BUZZER) == [BEEP]


@pytest.mark.parametrize("topic, data", [
    ("home/plant/soil", {"plants": [{"id": 2, "moisture_pct": 5}]}),
    ("home/node/cam/status", {"online": False}),
])
def test_other_warnings_never_sound_anything(house, topic, data):
    house.message(topic, data)
    assert alert_types(house) and house.sent(BUZZER) == []


# ---- old readings never sound anything ---------------------------------------------------------------------------


def test_a_fire_message_the_broker_had_stored_never_sounds_the_alarm(loop):
    house = House(loop)  # just started: nothing is known yet, so the stored message is used
    house.message(FIRE, {"flame": True, "gas_level": 8}, retained=True)
    assert ("fire", "critical") in alert_types(house)  # still an alert: a possible fire always counts
    assert house.sent(BUZZER) == []


def test_a_restart_with_a_saved_danger_does_not_sound_the_alarm(loop):
    first = quiet_house(loop)
    first.message(FIRE, {"flame": True, "gas_level": 8})
    restarted = House(loop, db=first.db, mold_hold_seconds=10)
    for _ in range(5):
        restarted.tick()
    assert restarted.sent(BUZZER) == []
    with pytest.raises(SilenceRefused):  # the saved danger still counts as a danger
        silence(restarted)


def test_time_passing_never_sounds_the_alarm_again(house):
    house.message(FIRE, {"flame": True, "gas_level": 8})
    for _ in range(3):
        wait(house, 3600)
        house.tick()
    assert house.sent(BUZZER) == [ALARM]


def test_old_climate_readings_cannot_raise_a_mold_beep(house):
    damp_and_warm_for(house, 5)
    wait(house, 3600)  # the readings are now far too old: the time must start again
    house.tick()
    house.message(ENV, {"temp_c": 24.0, "humidity": 80.0})
    assert house.sent(BUZZER) == []


# ---- repeated and simultaneous alerts ------------------------------------------------------------------------------


def test_each_new_critical_alert_sounds_the_alarm_again(house):
    house.message(FIRE, {"flame": True, "gas_level": 8})
    wait(house, 10)
    house.message(FIRE, {"flame": True, "gas_level": 8})  # within 30 s: the same alert is not raised again
    assert house.sent(BUZZER) == [ALARM]
    wait(house, 25)
    house.message(FIRE, {"flame": True, "gas_level": 8})  # a new fire alert: the board's 10 minutes start again
    assert house.sent(BUZZER) == [ALARM, ALARM]


def test_alerts_at_the_same_time_only_ever_sound_the_full_alarm(armed):
    armed.message(FIRE, {"flame": True, "gas_level": 85})
    armed.message(CAMERA, {"type": "person", "confidence": 0.95})
    armed.message(CAMERA, {"type": "smoke", "confidence": 0.95})  # within 30 s of the sensor's fire alert
    assert [t for t, _ in alert_types(armed)] == ["intrusion", "fire"]
    assert armed.sent(BUZZER) == [ALARM, ALARM]


def test_a_mold_beep_never_cuts_the_alarm_short(house):
    """The board stops at the end of the LAST "on" it got, so a 5-second beep would end the 10-minute alarm early."""
    house.message(FIRE, {"flame": False, "gas_level": 85})
    house.message(BUZZER_STATE, {"on": True})
    damp_and_warm_for(house, 20)
    assert ("mold_risk", "warning") in alert_types(house)
    assert house.sent(BUZZER) == [ALARM]


@pytest.mark.parametrize("why", ["reported_on", "open_critical", "danger", "recent_alarm"])
def test_no_mold_beep_while_the_alarm_is_or_may_be_sounding(loop, why):
    house = quiet_house(loop)
    if why == "reported_on":
        house.message(BUZZER_STATE, {"on": True})
    elif why == "open_critical":
        house.db.add_alert(house.now, "intrusion", "critical", "Possible intruder", {})
    elif why == "danger":
        house.message(FIRE, {"flame": False, "gas_level": 85}, retained=False)
        house.message(BUZZER_STATE, {"on": False})
        ack_all(house)
    else:  # sounded a minute ago, and the board has not reported it (yet)
        house.message(FIRE, {"flame": True, "gas_level": 8})
        house.message(FIRE, {"flame": False, "gas_level": 8})
        ack_all(house)
        house.message(BUZZER_STATE, {"on": False})
    house.published.clear()
    damp_and_warm_for(house, 20)
    assert ("mold_risk", "warning") in alert_types(house)
    assert house.sent(BUZZER) == []


# ---- silencing and recovery are unchanged --------------------------------------------------------------------------


def test_the_alarm_cannot_be_silenced_until_the_danger_has_ended_and_the_alert_is_seen(house):
    house.message(FIRE, {"flame": True, "gas_level": 8})
    house.message(BUZZER_STATE, {"on": True})
    with pytest.raises(SilenceRefused):
        silence(house)
    house.message(FIRE, {"flame": False, "gas_level": 8})  # a new reading ends the danger
    with pytest.raises(SilenceRefused):  # the fire alert is still open
        silence(house)
    ack_all(house)
    silence(house)
    assert house.sent(BUZZER) == [ALARM, {"action": "off"}]


def test_a_silenced_alarm_stays_silent_until_a_new_critical_alert(armed):
    armed.message(CAMERA, {"type": "person", "confidence": 0.95})
    ack_all(armed)
    silence(armed)
    armed.message(BUZZER_STATE, {"on": False})
    wait(armed, 5)
    armed.message(FIRE, {"flame": False, "gas_level": 8})  # normal readings
    assert armed.sent(BUZZER) == [ALARM, {"action": "off"}]
    wait(armed, 30)
    armed.message(CAMERA, {"type": "person", "confidence": 0.95})  # someone is still there: a new intrusion alert
    assert armed.sent(BUZZER) == [ALARM, {"action": "off"}, ALARM]


def test_the_app_still_cannot_sound_the_buzzer_for_a_time(house):
    with pytest.raises(SilenceRefused):
        house.message(FIRE, {"flame": True, "gas_level": 8})
        house.hub.set_actuator("buzzer", ActuatorCommand(action="on", seconds=4))


def test_an_unreachable_broker_still_saves_the_alert(house):
    house.reachable = False
    house.message(FIRE, {"flame": True, "gas_level": 8})
    assert ("fire", "critical") in alert_types(house)
    assert house.hub.tools.get_device_status()["devices"]["buzzer"]["pending_command"] is None
