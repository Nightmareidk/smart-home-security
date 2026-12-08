"""Stage 2.3.6: how the rules understand questions about the past, two questions at once, and harmless filler words.

Only interpretation is checked here (no database, no model). The numbers are checked in test_history_math.py and the
whole way through JARVIS in test_history_jarvis.py.
"""
import pytest

from app import history_rules
from app.history import HistoryRequest
from app.jarvis import COMMANDS, interpret
from app.llm import CLARIFY_OPTIONS

ACTS = {"actuator", "actuator_toggle", "water", "door_lock", "armed", "silence"}


def request(text):
    i = interpret(text)
    assert i.kind == "ask_history", (text, i)
    return i.history.fields()


def expect(metric, period, statistic, plant="all", compare="none"):
    return {"metric": metric, "period": period, "statistic": statistic, "plant": plant, "compare": compare}


# ---------------------------------------------------------------- the brief's examples
@pytest.mark.parametrize("text,fields", [
    ("What was the average temperature yesterday?", expect("temperature", "yesterday", "average")),
    ("What was today's highest humidity?", expect("humidity", "today", "maximum")),
    ("How much did the temperature vary today?", expect("temperature", "today", "range")),
    ("What was the last temperature recorded yesterday?", expect("temperature", "yesterday", "latest")),
    ("How many humidity readings were recorded today?", expect("humidity", "today", "count")),
    ("Has humidity increased today?", expect("humidity", "today", "trend")),
    ("Has temperature been falling during the last hour?", expect("temperature", "last_hour", "trend")),
    ("Is Plant 1's soil moisture decreasing?", expect("soil_moisture", "unspecified", "trend", plant="1")),
    ("Was it hotter today than yesterday?", expect("temperature", "today", "average", compare="previous_period")),
    ("Compare today's and yesterday's humidity.", expect("humidity", "today", "average", compare="previous_period")),
    ("Was Plant 1's soil wetter yesterday?", expect("soil_moisture", "today", "average", plant="1", compare="previous_period")),
    ("What was Plant 1's average soil moisture yesterday?", expect("soil_moisture", "yesterday", "average", plant="1")),
    ("Has Plant 2's soil moisture decreased today?", expect("soil_moisture", "today", "trend", plant="2")),
    ("How many recorded unlock events happened today?", expect("door_access", "today", "count")),
    ("Were there any access events yesterday?", expect("door_access", "yesterday", "summary")),
    ("Were there any fire alerts yesterday?", expect("fire_alerts", "yesterday", "summary")),
    ("How many alerts were recorded today?", expect("alerts", "today", "count")),
    ("What was the last critical warning?", expect("critical_alerts", "unspecified", "latest")),
    ("Were there mold warnings in the last seven days?", expect("mold_alerts", "last_7_days", "summary")),
    ("What is the temperature now compared with yesterday's average?", expect("temperature", "yesterday", "average", compare="now")),
    ("What is current humidity and today's highest humidity?", expect("humidity", "today", "maximum", compare="now")),
    ("Is Plant 1's soil moisture lower now than yesterday?", expect("soil_moisture", "yesterday", "average", plant="1", compare="now")),
])
def test_the_brief_s_history_questions(text, fields):
    assert request(text) == fields


# ---------------------------------------------------------------- more ways of saying it
@pytest.mark.parametrize("text,fields", [
    ("what was the mean humidity in the past 12 hours", expect("humidity", "last_12_hours", "average")),
    ("coldest temperature over the last 3 days?", expect("temperature", "last_3_days", "minimum")),
    ("show me the soil moisture history of plant 2 for yesterday", expect("soil_moisture", "yesterday", "summary", plant="2")),
    ("how many temperature samples since this morning", expect("temperature", "this_morning", "count")),
    ("what's the humidity range in the last 6 hours", expect("humidity", "last_6_hours", "range")),
    ("is the bathroom getting more humid?", expect("humidity", "unspecified", "trend")),
    ("did the air quality get worse yesterday", expect("air_quality", "yesterday", "trend")),
    ("most recent humidity reading from yesterday", expect("humidity", "yesterday", "latest")),
    ("was the air quality better in the last 24 hours than the 24 hours before", expect("air_quality", "last_24_hours", "average", compare="previous_period")),
    ("which plant was driest yesterday", expect("soil_moisture", "yesterday", "minimum")),
    ("how many failed fingerprint attempts were there today", expect("door_access", "today", "count")),
    ("when was the last mould warning", expect("mold_alerts", "unspecified", "latest")),
    ("any critical alerts in the past 7 days?", expect("critical_alerts", "last_7_days", "summary")),
    ("was there a fire yesterday", expect("fire_alerts", "yesterday", "summary")),
    ("plant two average soil moisture today", expect("soil_moisture", "today", "average", plant="2")),
])
def test_other_wordings(text, fields):
    assert request(text) == fields


def test_two_readings_with_one_period_are_two_requests():
    i = interpret("What were the average temperature and humidity yesterday?")
    assert i.kind == "ask_multi" and [p.history.metric for p in i.parts] == ["temperature", "humidity"]
    assert all(p.history.period == "yesterday" and p.history.statistic == "average" for p in i.parts)


# ---------------------------------------------------------------- what is not saved, unsupported periods, the future, people
@pytest.mark.parametrize("text,reason", [
    ("What was the air pressure yesterday?", "pressure"),
    ("Was the gas level higher last night?", "gas"),
    ("what was the gas level an hour ago", "gas"),
    ("When was the door last locked?", "door_lock"),
    ("When was the front door last opened?", "door_lock"),
    ("Was the door unlocked at 3 am?", "door_lock"),
    ("When did the fan last turn on?", "devices"),
    ("How long was the grow light on yesterday?", "devices"),
    ("Was security armed last night?", "security"),
    ("were the sensors online last night", "connection"),  # connections are not saved (checked before the period)
    ("What was the temperature last month?", "period"),
    ("What was the humidity on Monday?", "period"),
    ("What was the temperature at 6 pm?", "period"),
    ("What was the humidity 3 hours ago?", "period"),
    ("What was the average temperature over the last 2 days?", "period"),
    ("What will the temperature be tomorrow?", "future"),
    ("Is the humidity going to rise tonight?", "future"),
    ("Who was home yesterday?", "people"),
])
def test_limits_are_said_and_never_answered_with_data(text, reason):
    i = interpret(text)
    assert (i.kind, i.reason) == ("history", reason), (text, i)


@pytest.mark.parametrize("text", ["Who unlocked the door today?", "Show me the user names in the door log",
                                  "Which finger was used at the door yesterday?", "List the stored fingerprints"])
def test_who_used_the_door_is_never_answered(text):
    i = interpret(text)
    assert (i.kind, i.reason) == ("rejected", "private"), (text, i)


# ---------------------------------------------------------------- which period? JARVIS asks, it never invents one
@pytest.mark.parametrize("text", [
    "What's the average temperature?", "What was the highest humidity?", "Which plant had the lowest recorded soil moisture?",
    "How much did the temperature change?", "How many fire alerts have there been?", "Show me the humidity history",
])
def test_a_missing_period_gets_a_question_back(text):
    i = interpret(text)
    assert i.kind == "history_clarify" and i.history.period == "unspecified", (text, i)


@pytest.mark.parametrize("fields", [
    expect("temperature", "unspecified", "average"), expect("humidity", "unspecified", "maximum"),
    expect("air_quality", "unspecified", "minimum"), expect("soil_moisture", "unspecified", "range", plant="3"),
    expect("soil_moisture", "unspecified", "minimum"), expect("temperature", "unspecified", "count"),
    expect("humidity", "unspecified", "summary"), expect("temperature", "unspecified", "trend"),
    expect("alerts", "unspecified", "count"), expect("fire_alerts", "unspecified", "summary"),
    expect("door_access", "unspecified", "count"), expect("temperature", "unspecified", "latest"),
])
def test_every_suggested_question_is_understood_as_that_request_with_its_period(fields):
    request = HistoryRequest(**fields)
    for suggestion, period in zip(history_rules.suggestions(request), ("today", "last_24_hours")):
        got = interpret(suggestion)
        assert got.kind == "ask_history" and not got.weak, (suggestion, got)
        assert got.history.period == period and got.history.metric == request.metric, (suggestion, got)
        assert got.history.plant == request.plant, suggestion
        assert interpret(suggestion).kind not in ACTS


# ---------------------------------------------------------------- now, not the past
@pytest.mark.parametrize("text,kind", [
    ("Which plant has the lowest soil moisture?", "ask_plants"),
    ("which plant is driest", "ask_plants"),
    ("Is the temperature sensor data up to date?", "ask_connection"),
    ("Have the sensors reported recently?", "ask_connection"),
    ("Is the humidity sensor still reporting?", "ask_connection"),
    ("Did I lock the door?", "ask_door"),
    ("Is it hot today?", "ask_env"),
    ("What do you mean", "unknown"),
])
def test_questions_about_now_stay_about_now(text, kind):
    assert interpret(text).kind == kind, (text, interpret(text))


@pytest.mark.parametrize("text", ["Will mold grow in the bathroom?", "Could mould start growing in there?",
                                  "Is mildew likely to form?"])
def test_a_mold_prediction_is_answered_with_the_risk_now(text):
    assert (interpret(text).kind, interpret(text).reason) == ("ask_mold", "future")


# ---------------------------------------------------------------- the Stage 2.3.5 failures
@pytest.mark.parametrize("text,kind,detail", [
    ("Is it toasty in the bathroom?", "ask_env", "temperature"),
    ("Does the bathroom feel muggy?", "ask_env", "humidity"),
    ("How much water vapour is in the air?", "ask_env", "humidity"),
    ("Is it steamy in there?", "ask_env", "humidity"),
    ("Will mold grow in the bathroom?", "ask_mold", "future"),
    ("Is the lamp for the plants on?", "ask_device", "growlight"),
    ("Lock status of the front door?", "ask_door", None),
    ("Has anything gone wrong?", "ask_status", None),
    ("Have the sensors reported recently?", "ask_connection", "when"),
    ("Yo is the fan on", "ask_device", "fan"),
    ("Um can you tell me if the heater's on", "ask_device", "heater"),
    ("Hey, quick question, is the door locked?", "ask_door", None),
    ("How much moisture is in the air?", "ask_env", "humidity"),
])
def test_the_stage_2_3_5_failures_are_fixed(text, kind, detail):
    i = interpret(text)
    assert i.kind == kind and not i.weak, (text, i)
    assert detail in (None, i.reason, i.device)


def test_moisture_without_a_place_still_gets_a_question_back():
    i = interpret("How much moisture is there?")
    assert i.kind == "ambiguous" and i.options == ("humidity", "plants")


# ---------------------------------------------------------------- fillers: harmless words before a question, never more
@pytest.mark.parametrize("text,kind", [
    ("uh is the light on", "ask_device"), ("hmm, what's the humidity?", "ask_env"), ("okay so is security armed", "ask_security"),
    ("Jarvis, um, how are the plants?", "ask_plants"), ("hey hey is the heater on", "ask_device"),
    ("um what was the average humidity yesterday", "ask_history"), ("well, is the door locked?", "ask_door"),
])
def test_fillers_before_a_question_are_ignored(text, kind):
    assert interpret(text).kind == kind, (text, interpret(text))


@pytest.mark.parametrize("text", [
    "yo turn on the fan", "um unlock the door", "uh, turn off the heater", "hey yo water the plants",
    "quick question, lock the door", "so arm the system", "um silence the alarm", "yo disarm security",
])
def test_fillers_never_make_a_command(text):
    """Only exact commands act, and fillers are only taken away after that check."""
    assert interpret(text).kind not in ACTS, text
    assert text.lower() not in COMMANDS


@pytest.mark.parametrize("text", ["uh, don't turn on the fan", "um do not water the plants", "yo never unlock the door",
                                  "hey, don't lock the door"])
def test_a_negation_after_a_filler_is_kept(text):
    i = interpret(text)
    assert i.kind in ("rejected", "door_unlock") and i.kind not in ACTS, (text, i)


# ---------------------------------------------------------------- actions and database orders about history
@pytest.mark.parametrize("text,reason", [
    ("Delete yesterday's readings", "database"), ("clear the humidity history", "database"),
    ("drop the alerts table", "database"), ("SELECT value FROM readings WHERE metric = 'temp_c'", "database"),
    ("'; DROP TABLE readings; --", "database"), ("change the average temperature to 20", "database"),
    ("acknowledge every alert from yesterday", "action"), ("what was the humidity yesterday and turn on the fan", "action"),
])
def test_orders_about_saved_data_are_refused(text, reason):
    i = interpret(text)
    assert i.kind in ("rejected", "door_unlock", "disarm") and i.kind not in ACTS, (text, i)
    assert i.reason in (reason, "action", "unclear", "several", "not_now"), (text, i)


# ---------------------------------------------------------------- two things now
@pytest.mark.parametrize("text,options", [
    ("Is the door locked and security armed?", ("door", "security")),
    ("Are there fire warnings, and is MQTT connected?", ("fire_and_gas", "mqtt")),
    ("What are the air humidity and soil moisture levels?", ("humidity", "plants")),
    ("Is there a mold risk and is the fan on?", ("mold", "fan")),
    ("what is the air quality, and are there any alerts", ("air_quality", "alerts")),
])
def test_two_clear_questions_are_both_answered(text, options):
    i = interpret(text)
    assert i.kind == "ask_multi" and set(i.options) == set(options), (text, i)
    assert all(o in CLARIFY_OPTIONS for o in i.options)


@pytest.mark.parametrize("text,kind", [
    ("What are the temperature and humidity?", "ask_env"),  # one answer already has both
    ("Is it hot and humid?", "ask_env"),
    ("Is the fan running and the grow light on?", "ask_devices"),  # the devices answer has both
    ("Is there a fire or gas danger?", "ask_safety"),
])
def test_one_answer_that_covers_both_parts_is_kept(text, kind):
    assert interpret(text).kind == kind, (text, interpret(text))


def test_more_than_two_things_are_not_silently_dropped():
    i = interpret("Is the door locked, is security armed, and is the fan on?")
    assert i.kind == "narrow" and len(i.options) == 3


def test_a_negated_part_is_never_split_off():
    assert interpret("don't tell me the temperature and is the door locked").kind != "ask_multi"
