"""What JARVIS says about the house right now. The facts themselves are tested in test_house_tools.py."""
import asyncio
import copy

import pytest

from app.jarvis import COMMANDS, interpret
from house import House

ENV, SOIL, FIRE = "home/env/bathroom", "home/plant/soil", "home/sensor/fire"


@pytest.fixture(scope="module")
def loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture()
def house(loop):
    return House(loop)


@pytest.fixture()
def full(loop):
    """Everything is reporting, and nothing is wrong."""
    return House(loop).with_everything()


# ---- temperature and humidity ------------------------------------------------------------------------------


def test_each_question_gets_its_own_answer(house):
    house.message(ENV, {"temp_c": 24.1, "humidity": 52, "iaq": 80, "pressure_hpa": 1011})
    house.now += 4
    ago = "It was last updated 4 seconds ago."
    assert house.say("What is the temperature?").text == f"The temperature is 24.1°C. {ago}"
    assert house.say("What is the humidity?").text == f"The humidity is 52%. {ago}"
    assert house.say("What's the air quality?").text == f"The air quality is 80 out of 100. {ago}"
    assert house.say("What is the air pressure?").text == f"The air pressure is 1011 hPa. {ago}"
    both = "The temperature is 24.1°C and the humidity is 52%. They were last updated 4 seconds ago."
    assert house.say("How is the room environment?").text == both
    assert house.say("what are the temperature and humidity").text == both


def test_an_old_reading_is_never_given_as_the_current_one(house):
    house.message(ENV, {"temp_c": 24.1, "humidity": 52})
    house.now += 60
    assert house.say("what is the humidity").text == "The humidity is 52%. It was last updated 1 minute ago."
    house.now += 1
    assert house.say("what is the humidity").text == (
        "The last recorded humidity was 52%, but this reading is outdated. It was received 1 minute ago."
    )
    house.now += 6 * 3600
    for text in ("temperature", "how is the room environment", "is everything okay"):
        reply = house.say(text).text
        assert "outdated" in reply and "6 hours ago" in reply and "temperature is 24.1" not in reply, reply


def test_a_missing_reading_is_not_a_number(house):
    assert house.say("what is the temperature").text == "I have not received a temperature reading yet."
    assert house.say("what is the humidity").text == "I have not received a humidity reading yet."
    assert house.say("what is the air quality").text == "I do not have a current air quality reading."


def test_a_real_zero_is_a_reading(house):
    house.message(ENV, {"temp_c": 0, "humidity": 0})
    assert house.say("what is the temperature").text.startswith("The temperature is 0.0°C.")
    assert house.say("what is the humidity").text.startswith("The humidity is 0%.")


def test_an_invalid_reading_is_mentioned(house):
    house.message(ENV, {"temp_c": 24.1, "humidity": 900})
    assert house.say("what is the humidity").text == "The humidity reading I received was not valid, so I cannot tell you the humidity."
    house.message(ENV, {"temp_c": 24.1, "humidity": 52})
    house.now += 8
    house.message(ENV, {"temp_c": 24.1, "humidity": "wet"})
    assert house.say("what is the humidity").text == (
        "The newest humidity reading was not valid. The last recorded humidity was 52%, received 8 seconds ago, so I cannot confirm it now."
    )


def test_a_stored_reading_has_no_known_time(house):
    house.message(ENV, {"temp_c": 24.1, "humidity": 52}, retained=True)
    assert house.say("what is the temperature").text == (
        "The last recorded temperature was 24.1°C, but I do not know when it was measured, so I cannot confirm it now."
    )


def test_a_lost_connection_is_explained(house):
    house.message(ENV, {"temp_c": 24.1, "humidity": 52})
    house.now += 4
    house.hub.mqtt_down()
    assert house.say("what is the temperature").text == (
        "The last recorded temperature was 24.1°C, received 4 seconds ago, but the server is not connected to the MQTT broker, "
        "so I cannot confirm it now."
    )
    house.hub.mqtt_up()
    house.message("home/node/plant/status", {"online": False})
    assert "but the plant board is offline, so I cannot confirm it now." in house.say("what is the temperature").text


def test_with_no_reading_and_no_connection_both_are_said(loop):
    reply = House(loop, connected=False).say("what is the temperature").text
    assert reply == "I have not received a temperature reading yet. The server is not connected to the MQTT broker."


HUMIDITY_OLD = "The last recorded humidity was 52%, but this reading is outdated. It was received 3 minutes ago."


def test_each_climate_sensor_is_described_on_its_own(house):
    house.message(ENV, {"temp_c": 24, "humidity": 52})
    house.now += 180
    house.message(ENV, {"temp_c": 25.3})
    house.now += 2
    fresh = "The temperature is 25.3°C. It was last updated 2 seconds ago."
    assert house.say("What is the temperature?").text == fresh
    assert house.say("What is the humidity?").text == HUMIDITY_OLD
    assert house.say("How is the room environment?").text == (
        f"{fresh} {HUMIDITY_OLD} I cannot fully assess the room environment without a current humidity reading."
    )
    reply = house.say("is everything okay").text
    assert f"{fresh} {HUMIDITY_OLD} I cannot check the mold risk now." in reply


def test_the_other_way_round_and_with_nothing_current(house):
    house.message(ENV, {"humidity": 52})
    assert house.say("What is the temperature?").text == "I have not received a temperature reading yet."
    assert house.say("How is the room environment?").text == (
        "I have not received a temperature reading yet. The humidity is 52%. It was last updated just now. "
        "I cannot fully assess the room environment without a current temperature reading."
    )
    house.message(ENV, {"temp_c": 24})
    house.now += 61
    house.message(ENV, {"humidity": 53})
    assert house.say("How is the room environment?").text.startswith("The last recorded temperature was 24.0°C, but this reading is outdated.")
    house.now += 61
    assert house.say("How is the room environment?").text.endswith(
        "I cannot assess the room environment without current temperature and humidity readings."
    )


def test_an_invalid_humidity_does_not_hide_the_temperature(house):
    house.message(ENV, {"temp_c": 24, "humidity": 52, "iaq": 80})
    house.now += 5
    house.message(ENV, {"temp_c": 25.3, "humidity": "wet", "iaq": 81})
    assert house.say("what is the temperature").text == "The temperature is 25.3°C. It was last updated just now."
    assert house.say("what is the air quality").text == "The air quality is 81 out of 100. It was last updated just now."
    reply = house.say("how is the room environment").text
    assert "The newest humidity reading was not valid." in reply
    assert reply.endswith("I cannot fully assess the room environment without a current humidity reading.")


def test_not_every_sensor_is_fresh_if_only_the_temperature_is(full):
    full.now += 61
    full.message(ENV, {"temp_c": 25})
    full.message(FIRE, {"flame": False, "gas_level": 8})
    full.message(SOIL, {"plants": [{"id": 1, "moisture_pct": 40}]})
    reply = full.say("why are there no new readings").text
    assert "every sensor" not in reply and "The humidity readings are outdated." in reply, reply
    full.message(ENV, {"humidity": 50})
    assert full.say("why are there no new readings").text.startswith("I am receiving new readings from every sensor.")


# ---- devices and the door ------------------------------------------------------------------------------------


def test_device_answers_give_the_last_report(house):
    assert house.say("is the fan running").text == "I have not received a report about the fan, so I do not know if it is on or off."
    house.message("home/actuator/fan/state", {"on": True})
    house.now += 5
    assert house.say("Is the fan running?").text == "The fan was last reported as on 5 seconds ago."
    house.message("home/actuator/fan/state", {"on": False})
    assert house.say("is the fan on").text == "The fan was last reported as off just now."


def test_age_alone_does_not_make_a_device_state_doubtful(house):
    """The boards only report a change, so a light that has been on for two days has an old report."""
    house.message("home/actuator/light/state", {"on": True})
    house.now += 2 * 86400
    assert house.say("is the light on").text == "The light was last reported as on 2 days ago."


def test_a_sent_command_is_not_a_report(house):
    house.message("home/actuator/fan/state", {"on": False})
    house.now += 60
    house.say("turn on the fan")
    house.now += 3
    assert house.say("is the fan on").text == (
        "The fan was last reported as off 1 minute ago. A command to turn it on was sent 3 seconds ago, but it is not confirmed yet."
    )
    house.message("home/actuator/fan/state", {"on": True})
    assert house.say("is the fan on").text == "The fan was last reported as on just now."


@pytest.mark.parametrize("problem", ["time", "reconnected", "broker", "board"])
def test_a_device_state_that_cannot_be_confirmed(house, problem):
    house.message("home/actuator/fan/state", {"on": True}, **({"retained": True} if problem == "time" else {}))
    house.now += 5
    if problem in ("broker", "reconnected"):
        house.hub.mqtt_down()
    if problem == "reconnected":
        house.hub.mqtt_up()
    if problem == "board":
        house.message("home/node/plant/status", {"online": False})
    reply = house.say("is the fan on").text
    assert reply.startswith("The fan was last reported as on") and reply.endswith("I cannot confirm its current state.")
    assert {"time": "do not know when", "reconnected": "has reconnected", "broker": "not connected to the MQTT broker", "board": "plant board is offline"}[problem] in reply


def test_working_is_more_than_a_report_can_show(house):
    house.message("home/actuator/fan/state", {"on": True})
    assert house.say("is the fan working").text == (
        "The fan was last reported as on just now. This report cannot show if it is physically working."
    )


def test_the_pump_and_buzzer_can_be_asked_about_but_have_no_new_commands(house):
    house.message("home/actuator/pump/state", {"on": True})
    house.message("home/actuator/buzzer/state", {"on": False})
    assert house.say("is the pump running").text == "The pump was last reported as on just now."
    assert house.say("is the buzzer on").text == "The buzzer was last reported as off just now."
    assert house.calls == []
    assert len(COMMANDS) == 958 and not any("pump" in command for command in COMMANDS)


def test_several_devices_can_be_asked_about_together(house):
    house.message("home/actuator/fan/state", {"on": True})
    reply = house.say("which devices are on").text
    assert "The fan was last reported as on just now." in reply
    assert "I have no reports about the light" in reply


def test_door_answers_are_about_the_lock(house):
    assert house.say("is the door locked").text == "I have not received a report about the door lock, so I do not know if it is locked."
    house.message("home/door/state", {"locked": True})
    house.now += 300
    assert house.say("is the door locked").text == "The door was last reported as locked 5 minutes ago."
    assert house.say("is the door open").text == (
        "The door was last reported as locked 5 minutes ago. I can only check the lock, not whether the door is open."
    )
    house.message("home/node/door/status", {"online": False})
    assert house.say("is the door locked").text.endswith("but the door board is offline, so I cannot confirm its current state.")


def test_security_says_what_the_server_knows(loop):
    house = House(loop, armed=True)
    assert house.say("is the system armed").text.startswith("Security is armed on the server.")
    assert house.say("is security on").text.startswith("Security is armed on the server.")
    house.hub.mqtt_down()
    assert "cannot receive camera, sensor or door events" in house.say("is security on").text
    assert House(loop).say("is the system armed").text.startswith("Security is not armed on the server.")


# ---- fire, gas and safety -------------------------------------------------------------------------------------

SAFETY_QUESTIONS = [
    "Is there a fire?", "Is there a gas leak?", "Is my house safe?", "Is everything okay?", "Are there any dangers?",
    "Is there an emergency?", "is there any smoke", "are we safe", "am I in danger", "fire", "help, there is a fire",
    "what should I do in an emergency", "status", "How is my house doing today?",
]
SAYS_SAFE = ("house is safe", "everything is okay", "is fine", "all good", "no fire", "no gas leak")


def no_promise(reply):
    text = reply.replace("cannot confirm that the house is safe", "").replace("cannot prove that the whole house is safe", "").lower()
    return not any(words in text for words in SAYS_SAFE)


@pytest.mark.parametrize("question", SAFETY_QUESTIONS)
def test_danger_comes_first(full, question):
    full.message(FIRE, {"flame": True, "gas_level": 85})
    full.now += 3
    reply = full.say(question).text
    assert reply.startswith("Danger: ")
    assert "flame sensor is detecting a flame, updated 3 seconds ago" in reply
    assert "gas level is 85 out of 100, which is at or above the limit of 60, updated 3 seconds ago" in reply
    assert "call emergency services" in reply and no_promise(reply), reply


@pytest.mark.parametrize("question", SAFETY_QUESTIONS)
@pytest.mark.parametrize("data,words", [({"flame": True, "gas_level": 8}, "flame"), ({"flame": False, "gas_level": 60}, "gas")])
def test_an_old_danger_does_not_become_safe(full, question, data, words):
    full.message(FIRE, data)
    for alert in full.db.alerts(10):
        full.db.ack_alert(alert["id"])
    full.now += 3600
    reply = full.say(question).text
    assert reply.startswith("Warning: ") and words in reply.split(".")[0] and "1 hour ago" in reply
    assert "treat it as a real danger" in reply and no_promise(reply), reply


@pytest.mark.parametrize("question", SAFETY_QUESTIONS)
def test_old_normal_safety_readings_do_not_show_that_it_is_safe(full, question):
    full.now += 61
    reply = full.say(question).text
    assert "outdated" in reply and "I cannot confirm that the house is safe" in reply and no_promise(reply), reply


@pytest.mark.parametrize("question", SAFETY_QUESTIONS)
def test_missing_safety_readings_do_not_show_that_it_is_safe(house, question):
    reply = house.say(question).text
    assert "I have not received a" in reply and "I cannot confirm that the house is safe" in reply and no_promise(reply), reply


@pytest.mark.parametrize("question", SAFETY_QUESTIONS)
def test_safety_answers_mention_a_lost_connection(full, question):
    full.hub.mqtt_down()
    reply = full.say(question).text
    assert "not connected to the MQTT broker" in reply and "I cannot confirm that the house is safe" in reply and no_promise(reply), reply


@pytest.mark.parametrize("question", SAFETY_QUESTIONS)
def test_safety_answers_mention_a_critical_alert_when_the_sensors_are_normal(full, question):
    full.db.add_alert(full.now, "intrusion", "critical", "Possible intruder", {})
    reply = full.say(question).text
    assert reply.startswith("There is 1 open critical alert. The latest is: Possible intruder."), reply
    assert no_promise(reply), reply


@pytest.mark.parametrize("question", SAFETY_QUESTIONS)
def test_even_normal_readings_are_not_a_promise(full, question):
    full.now += 4
    reply = full.say(question).text
    assert "cannot prove that the whole house is safe" in reply and "4 seconds ago" in reply and no_promise(reply), reply


@pytest.mark.parametrize("question", ["is there a fire", "is my house safe", "is everything okay"])
@pytest.mark.parametrize("age", [0, 3600])
def test_a_danger_is_not_followed_by_a_mild_ending(full, question, age):
    full.message(FIRE, {"flame": True, "gas_level": 8})
    full.now += age
    reply = full.say(question).text
    assert "cannot prove" not in reply and "cannot confirm that the house is safe" not in reply, reply


@pytest.mark.parametrize("question", ["is there a gas leak", "is my house safe", "is everything okay"])
def test_an_open_critical_alert_is_a_reason_that_safety_is_not_confirmed(full, question):
    full.db.add_alert(full.now, "intrusion", "critical", "Possible intruder", {})
    assert full.say(question).text.endswith("I cannot confirm that the house is safe, because there is an open critical alert.")
    full.now += 61
    reply = full.say(question).text
    assert "because there is an open critical alert and I have no current information about " in reply, reply


def test_fire_and_gas_are_answered_separately(full):
    full.message(FIRE, {"flame": False, "gas_level": 12})
    fire, gas = full.say("is there a fire").text, full.say("is there a gas leak").text
    assert "The flame sensor detected no flame in its latest reading, just now." in fire and "gas level" not in fire
    assert "The gas level is 12 out of 100, which is below the limit of 60, updated just now." in gas and "flame" not in gas


def test_one_missing_safety_sensor_is_named(house):
    house.message(FIRE, {"flame": False})
    reply = house.say("is my house safe").text
    assert "detected no flame" in reply and "I have not received a gas reading yet." in reply
    assert "0 out of 100" not in reply and "I cannot confirm that the house is safe" in reply


def test_danger_is_said_whichever_sensor_was_asked_about(full):
    full.message(FIRE, {"flame": True, "gas_level": 8})
    assert full.say("is there a gas leak").text.startswith("Danger: the flame sensor")
    full.message(FIRE, {"flame": False, "gas_level": 90})
    assert full.say("is there a fire").text.startswith("Danger: the gas level")


def test_a_message_without_the_flame_sensor_does_not_clear_a_flame(full):
    full.message(FIRE, {"flame": True, "gas_level": 8})
    for alert in full.db.alerts(10):
        full.db.ack_alert(alert["id"])
    full.now += 61
    full.message(FIRE, {"gas_level": 8})
    assert full.say("is there a fire").text.startswith("Warning: the last flame reading showed danger")
    reply = full.say("silence the alarm")
    assert reply.ok is False and "flame or gas" in reply.text
    # Only the alarm that the live flame sounded by itself (S06): the refused request sent nothing.
    assert full.sent("home/actuator/buzzer/command") == [{"action": "on", "seconds": 600}]

    full.message(FIRE, {"flame": False})
    assert full.say("silence the alarm").ok is True


def test_a_stored_normal_message_does_not_clear_a_danger(full):
    full.message(FIRE, {"flame": True, "gas_level": 90})
    full.now += 5
    full.message(FIRE, {"flame": False, "gas_level": 1}, retained=True)
    assert full.say("is there a fire").text.startswith("Danger: ")
    assert full.say("silence the alarm").ok is False


# ---- connections ------------------------------------------------------------------------------------------------


def test_the_broker_question_is_about_the_broker(full):
    full.now += 120
    assert full.say("Is the MQTT broker connected?").text == (
        "The server received your message. It connected to the MQTT broker 2 minutes ago, and it is still connected."
    )
    full.hub.mqtt_down()
    full.now += 30
    assert full.say("is the mqtt broker connected").text == (
        "The server received your message, but it is not connected to the MQTT broker. It lost the connection 30 seconds ago."
    )


def test_a_connected_broker_does_not_mean_connected_boards(house):
    for question in ("is the hardware online", "are the sensors connected"):
        reply = house.say(question).text
        assert "connected to the MQTT broker" in reply
        assert "I have no status from the plant, door and camera boards." in reply
        assert "I have not received any temperature, humidity, soil, flame or gas readings." in reply


def test_board_answers_say_what_online_means(full):
    full.message("home/node/cam/status", {"online": False})
    reply = full.say("Is the hardware online?").text
    assert "The camera board is offline." in reply and "The plant and door boards are online." in reply
    assert "Online means that a board is connected to the broker. It does not prove that its sensors or devices work." in reply


def test_board_status_is_not_trusted_without_the_broker(full):
    full.hub.mqtt_down()
    reply = full.say("is the plant board online").text
    assert "cannot check the plant, door and camera boards" in reply and "are online" not in reply
    full.hub.mqtt_up()
    assert "has not been confirmed since the server reconnected" in full.say("is the plant board online").text


def test_when_the_sensors_last_reported(full):
    full.now += 10
    full.message(FIRE, {"flame": False, "gas_level": 8})
    full.now += 5
    reply = full.say("When did the sensors last report?").text
    assert "The temperature, humidity and soil readings were last updated 15 seconds ago." in reply
    assert "The flame and gas readings were last updated 5 seconds ago." in reply


@pytest.mark.parametrize("cause", ["broker", "board", "unknown", "none", "never"])
def test_why_there_are_no_readings(loop, cause):
    house = House(loop) if cause == "never" else House(loop).with_everything()
    if cause in ("broker", "board", "unknown"):
        house.now += 300
    if cause == "broker":
        house.hub.mqtt_down()
    if cause == "board":
        house.message("home/node/plant/status", {"online": False})
    reply = house.say("Why am I not receiving sensor readings?").text
    expected = {
        "broker": "because the server is not connected to the MQTT broker",
        "board": "because the plant board is offline",
        "unknown": "I cannot tell if the cause is a sensor, the board or its Wi-Fi",
        "none": "I am receiving new readings from every sensor",
        "never": "I cannot tell if the cause is a sensor, the board or its Wi-Fi",
    }[cause]
    assert expected in reply, reply


# ---- plants and mold ----------------------------------------------------------------------------------------------


def test_plant_answers_have_a_time_for_each_plant(house):
    assert house.say("how are the plants").text == "I have not received any soil readings yet."
    house.message(SOIL, {"plants": [{"id": 1, "moisture_pct": 12}, {"id": 2, "moisture_pct": 48}]})
    house.now += 50
    house.message(SOIL, {"plants": [{"id": 2, "moisture_pct": 47}]})
    house.now += 20
    assert house.say("how are the plants").text == (
        "The last recorded soil moisture for plant 1 was 12%, but this reading is outdated. It was received 1 minute ago. "
        "It was below the dry limit of 25%. "
        "The soil moisture for plant 2 is 47%. It was last updated 20 seconds ago."
    )


def test_mold_risk_is_not_confirmed_by_old_readings(house):
    assert "I have not received a temperature or humidity reading yet." in house.say("is there a mold risk").text
    house.message(ENV, {"temp_c": 25, "humidity": 60})
    assert house.say("is there a mold risk").text == "No mold risk right now. The humidity is 60%. It was last updated just now."
    house.now += 61
    reply = house.say("is there a mold risk").text
    assert reply.startswith("I cannot confirm the mold risk right now.") and "outdated" in reply and "No mold risk" not in reply


def test_a_mold_risk_from_old_readings_is_still_mentioned(house):
    damp_for_two_minutes(house)
    assert house.say("is there a mold risk").text == (
        "Yes, there is a mold risk. The temperature is 25.0°C and the humidity is 80%. They were last updated just now. "
        "Turn on the fan or open a window."
    )
    house.now += 61
    house.tick()
    reply = house.say("is there a mold risk").text
    assert reply.startswith("I cannot confirm the mold risk right now.") and "outdated" in reply
    assert reply.endswith("There is 1 open mold warning. I cannot tell if the risk has ended.")
    for alert in house.db.alerts(10):
        house.db.ack_alert(alert["id"])  # someone has seen it, which does not end the risk
    assert house.say("is there a mold risk").text.endswith("There was a mold warning earlier. I cannot tell if the risk has ended.")
    assert "There was a mold warning earlier. I cannot tell if the risk has ended." in house.say("is everything okay").text


def damp_for_two_minutes(house):
    for _ in range(3):
        house.message(ENV, {"temp_c": 25, "humidity": 80})
        house.now += 40
    house.message(ENV, {"temp_c": 25, "humidity": 80})


@pytest.mark.parametrize("known", ["temp_c", "humidity"])
def test_one_current_reading_is_not_enough_for_mold(house, known):
    house.message(ENV, {"temp_c": 10, "humidity": 10})
    house.now += 61
    house.message(ENV, {known: 10})
    reply = house.say("is there a mold risk").text
    assert reply.startswith("I cannot confirm the mold risk right now.") and "outdated" in reply
    assert "No mold risk" not in reply and "warning" not in reply


def test_after_a_gap_the_warning_is_kept_but_the_time_starts_again(house):
    damp_for_two_minutes(house)
    house.now += 300
    house.message(ENV, {"temp_c": 25, "humidity": 81})
    start = "The air is damp and warm, and an earlier mold warning has not ended."
    assert house.say("is there a mold risk").text == (
        f"{start} Some readings were missing, so I started measuring the time again. "
        "The temperature is 25.0°C and the humidity is 81%. They were last updated just now. Turn on the fan or open a window."
    )
    summary = house.say("is everything okay").text
    assert start in summary and "There is a mold risk" not in summary
    damp_for_two_minutes(house)
    assert house.say("is there a mold risk").text.startswith("Yes, there is a mold risk.")
    assert "There is a mold risk." in house.say("is everything okay").text


def test_mold_after_reconnecting_needs_new_readings(house):
    house.message(ENV, {"temp_c": 25, "humidity": 60})
    house.hub.mqtt_down()
    house.hub.mqtt_up()
    assert house.say("is there a mold risk").text == (
        "I cannot confirm the mold risk right now. The temperature is 25.0°C and the humidity is 60%. They were last updated just now. "
        "The server has reconnected to the MQTT broker, so I need a new reading of both."
    )


def test_an_open_warning_from_before_a_restart_is_mentioned(house):
    house.db.add_alert(house.now, "mold_risk", "warning", "Mold risk", {})
    # None of these is a mold warning.
    house.db.add_alert(house.now, "mold_risk", "info", "Humidity and temperature are back to safe levels.", {})
    add_alerts(house, 3)
    add_alerts(house, 1, "critical", "fire")
    reply = house.say("is there a mold risk").text
    assert reply.endswith("There is 1 open mold warning. I cannot tell if the risk has ended.")
    house.message(ENV, {"temp_c": 25, "humidity": 80})
    assert house.say("is there a mold risk").text == (
        "Conditions are building, but they have not lasted long enough for a new mold warning. There is 1 open mold warning. "
        "The temperature is 25.0°C and the humidity is 80%. They were last updated just now."
    )
    house.message(ENV, {"temp_c": 25, "humidity": 50})
    house.db.add_alert(house.now, "mold_risk", "warning", "Mold risk", {})
    assert house.say("is there a mold risk").text == (
        "No mold risk right now. The humidity is 50%. It was last updated just now. There are 2 open mold warnings from earlier."
    )


# ---- alerts ----------------------------------------------------------------------------------------------------------


def add_alerts(house, count, severity="warning", kind="plant_dry"):
    return [house.db.add_alert(house.now, kind, severity, f"{kind} number {n}", {}) for n in range(count)]


def test_alert_counts_are_complete_and_critical_alerts_come_first(house):
    assert house.say("any alerts").text == "There are no open alerts."
    (critical,) = add_alerts(house, 1, "critical", "intrusion")
    add_alerts(house, 120)
    add_alerts(house, 2, "info", "unknown_person")
    reply = house.say("any alerts").text
    assert reply.startswith("There is 1 open critical alert. The latest is: intrusion number 0.")
    assert "There are 123 open alerts in total: 1 critical alert, 120 warnings and 2 information messages." in reply
    assert "possible intruder (1), dry plant (120) and unknown person (2)" in reply
    assert "There are 123 open alerts" in house.say("is everything okay").text
    house.db.ack_alert(critical)
    reply = house.say("any critical alerts").text
    assert reply.startswith("There are no open critical alerts.") and "122 open alerts" in reply


def test_one_alert_is_not_called_alerts(house):
    add_alerts(house, 1)
    assert "There is 1 open alert in total: 1 warning." in house.say("any alerts").text


def test_an_old_dry_reading_does_not_raise_new_alerts(house):
    house.message(SOIL, {"plants": [{"id": 1, "moisture_pct": 12}, {"id": 2, "moisture_pct": 50}]})
    for _ in range(3):
        house.now += 400
        house.message(SOIL, {"plants": [{"id": 2, "moisture_pct": 50}]})
    assert [a["message"] for a in house.db.alerts(10)] == ["Plant 1 is dry (12%)."]
    house.now += 400
    # Stage 2.5 fix: a new reading in the SAME dry spell no longer raises another warning (they piled up to 69 with the
    # simulator). After the plant recovered, a new dry spell does.
    house.message(SOIL, {"plants": [{"id": 1, "moisture_pct": 11}]})
    assert [a["message"] for a in house.db.alerts(10)] == ["Plant 1 is dry (12%)."]
    house.now += 400
    house.message(SOIL, {"plants": [{"id": 1, "moisture_pct": 50}]})
    house.now += 400
    house.message(SOIL, {"plants": [{"id": 1, "moisture_pct": 11}]})
    assert [a["message"] for a in house.db.alerts(10)] == ["Plant 1 is dry (11%).", "Plant 1 is dry (12%)."]
    assert all(not a["acknowledged"] for a in house.db.alerts(10))


def test_an_old_flame_reading_does_not_raise_new_alerts_but_every_new_one_can(house):
    house.message(FIRE, {"flame": True, "gas_level": 8})
    house.now += 60
    house.message(FIRE, {"gas_level": 8})
    assert len(house.db.alerts(10)) == 1
    house.message(FIRE, {"flame": True})
    assert len(house.db.alerts(10)) == 2


def test_stored_messages_are_not_saved_as_new_history(house):
    house.message(ENV, {"temp_c": 25, "humidity": 90}, retained=True)
    house.message(SOIL, {"plants": [{"id": 1, "moisture_pct": 5}]}, retained=True)
    assert house.db.readings("temp_c", 10) == [] and house.db.readings("soil_1", 10) == []
    assert house.db.alerts(10) == [] and house.hub.state.mold_since is None
    house.message(FIRE, {"flame": True}, retained=True)  # a possible fire always counts
    assert [a["type"] for a in house.db.alerts(10)] == ["fire"]


# ---- the house summary ---------------------------------------------------------------------------------------------------


def test_the_summary_is_useful_and_honest(full):
    full.message(ENV, {"temp_c": 24.1, "humidity": 52})
    full.now += 4
    reply = full.say("Is everything okay?").text
    for part in (
        "The flame sensor detected no flame in its latest reading, 4 seconds ago.",
        "The gas level is 8 out of 100",
        "Security is not armed on the server.",
        "The door was last reported as locked 4 seconds ago.",
        "The temperature is 24.1°C and the humidity is 52%. They were last updated 4 seconds ago.",
        "Plant 1 is dry (12%).",
        "connected to the MQTT broker",
        "There is 1 open alert in total: 1 warning.",
    ):
        assert part in reply, (part, reply)


def test_the_summary_names_what_it_cannot_confirm(house):
    for board in ("plant", "door"):
        house.message(f"home/node/{board}/status", {"online": True})
    house.message("home/node/cam/status", {"online": False})
    house.message(FIRE, {"flame": False})
    reply = house.say("is everything okay").text
    assert "I cannot confirm that the house is safe" in reply, reply
    end = reply.split("I cannot confirm that the house is safe")[1]
    for part in ("the gas reading", "the door lock", "the camera board"):
        assert part in end, (part, end)
    assert "the flame reading" not in end


# ---- understanding the question ------------------------------------------------------------------------------------------

QUESTIONS = {
    "ask_env": [
        "how hot is it", "is it warm in here", "how humid is it", "what's the temp", "tell me the humidity please",
        "could you tell me the temperature", "how is the bathroom", "what are the conditions in the room", "how's the air quality",
        "what is the room temperature", "can you check the humidity", "do you know the temperature",
    ],
    "ask_device": [
        "is the fan running", "is the heater still on", "is my humidifier on", "what is the state of the fan", "fan status",
        "is the water pump on", "is the light in the bathroom on", "are the lights on", "is the fan working", "is the siren on",
    ],
    "ask_devices": ["which devices are on", "are the fan and the light on", "what is turned on", "are any devices running"],
    "ask_door": ["is the door locked", "is the front door open", "is the door closed", "door", "what is the state of the door"],
    "ask_security": ["is the system armed", "is security on", "is the house armed", "is the alarm system armed", "security status", "is security off"],
    "ask_safety": [text for text in SAFETY_QUESTIONS[:12] if text != "Is everything okay?"] + ["is it safe to come home", "is gas detected", "why is there a fire alert", "do you smell gas", "gas level"],
    "ask_status": ["is everything okay", "status", "how is my house doing today", "give me a status update", "is all well at the house"],
    "ask_connection": [
        "Is the MQTT broker connected?", "Are the sensors connected?", "Is the hardware online?", "Why am I not receiving sensor readings?",
        "When did the sensors last report?", "is the plant board online", "is the camera offline", "are the sensors working", "why are there no readings",
        "when were the readings last updated", "how old are the readings", "are the boards connected", "is the door board online",
    ],
    "ask_alerts": ["any alerts", "how many alerts are open", "are there any warnings", "any critical alerts", "Summarize my security alerts"],
    "ask_plants": ["how are the plants", "do the plants need water", "soil moisture", "is plant 1 dry"],
    "ask_mold": ["is there a mold risk", "mold", "could there be mould in the bathroom"],
}


@pytest.mark.parametrize("kind,text", [(kind, text) for kind, texts in QUESTIONS.items() for text in texts])
def test_natural_questions_are_understood_and_change_nothing(loop, kind, text):
    assert interpret(text).kind == kind
    for make in (lambda: House(loop, armed=True, connected=False), lambda: House(loop, armed=True).with_everything()):
        house = make()
        add_alerts(house, 1, "critical", "fire")
        before = house.everything()
        assert house.say(text).ok is True
        assert house.everything() == before


@pytest.mark.parametrize(
    "text,kind",
    [
        # Stage 2.3.6: these two were refused as "history". The saved fire alerts now answer them.
        ("was there a fire yesterday", "ask_history"),
        ("when was the last fire", "ask_history"),
        ("were the sensors online last night", "history"),
        ("when did the fan last turn on", "history"),
        ("did the sensors report yesterday", "history"),
        ("when did the sensors last report on Monday", "history"),
        ("what was the gas level an hour ago", "history"),
        ("is it safe to turn on the heater", "rejected"),
        # Stage 2.3.5: was "rejected" ("I cannot explain or give advice"). A "why" about a warning the house raised is now
        # answered with the open alerts (they say what was raised), like "why am I getting a mold warning?".
        ("why am I receiving dry-soil alerts", "ask_alerts"),
        ("why is the fan on", "rejected"),
        ("is the fan on fire? turn it off", "rejected"),
        ("if there is a fire unlock the door", "door_unlock"),
        ("there is a fire, open the door", "door_unlock"),
        ("there is a fire, turn off security", "disarm"),
        ("the heater is on fire", "rejected"),
        ("turn on the fan if the room is hot", "rejected"),
        ("reconnect the sensors", "unknown"),
        ("what is the weather", "unknown"),
        ("is it cold outside", "unknown"),
        ("what is the humidity outdoors", "unknown"),
    ],
)
def test_other_sentences_are_not_taken_for_these_questions(loop, text, kind):
    assert interpret(text).kind == kind
    house = House(loop, armed=True).with_everything()
    before = house.everything()
    house.say(text)
    assert house.everything() == before


def test_every_answer_is_safe_for_the_microphone_to_hear(loop):
    """JARVIS reads its answers aloud, so none of them may be a command."""
    texts = [text for group in QUESTIONS.values() for text in group]
    said = set()
    for change in ("none", "old", "broker", "board", "danger", "invalid", "stored", "empty"):
        house = House(loop) if change in ("stored", "empty") else House(loop).with_everything()
        if change == "old":
            house.now += 4000
        elif change == "broker":
            house.hub.mqtt_down()
        elif change == "board":
            house.message("home/node/plant/status", {"online": False})
        elif change == "danger":
            house.message(FIRE, {"flame": True, "gas_level": 99})
        elif change == "invalid":
            for topic in (ENV, FIRE, SOIL, "home/door/state", "home/actuator/fan/state"):
                house.message(topic, {"temp_c": "x", "humidity": "x", "flame": 3, "gas_level": -1, "plants": 5, "locked": 1, "on": 1})
        elif change == "stored":
            house.message(ENV, {"temp_c": 20, "humidity": 50}, retained=True)
            house.message("home/actuator/fan/state", {"on": True}, retained=True)
        said |= {house.say(text).text for text in texts}
    assert len(said) > 100
    for text in said:
        assert interpret(text).kind not in {"actuator", "actuator_toggle", "water", "door_lock", "armed", "silence"}, text
        assert "None" not in text and "{" not in text and "  " not in text, text


def test_asking_does_not_change_the_state_that_is_shown_in_the_app(full):
    shown = copy.deepcopy(full.hub.snapshot())
    for texts in QUESTIONS.values():
        for text in texts:
            full.say(text)
    assert full.hub.snapshot() == shown
    assert set(shown) == {"env", "soil", "fire", "door", "actuators", "armed", "nodes", "people", "mold", "last_camera", "ts"}
