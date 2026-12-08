"""Stage 2.3.6 through all of JARVIS: history and two-part questions in every mode, from the rules and from both models,
with the same words, the same safety and the same privacy as every other answer.

Every model is a fake (test_intelligence.py) or a real provider with a pretend HTTP server. Nothing here needs Ollama, a
GPU, the internet, a key or the free cloud quota.
"""
import asyncio
import json
import os
import sqlite3
import time
from datetime import datetime
from zoneinfo import ZoneInfo

os.environ["HOME_MQTT_ENABLED"] = "false"
os.environ["HOME_DB_PATH"] = ":memory:"
os.environ["HOME_API_TOKEN"] = "test-token"

import httpx  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import history, jarvis, llm  # noqa: E402
from app import jarvis_answers as answers  # noqa: E402
from app.db import Database  # noqa: E402
from app.history import HistoryRequest  # noqa: E402
from app.intelligence import Intelligence  # noqa: E402
from app.llm import CLARIFY_OPTIONS, Choice, GroqProvider, LlmError, OllamaProvider, read_choice, read_groq_choice  # noqa: E402
from app.main import app  # noqa: E402
from house import House  # noqa: E402
from test_groq import KEY, Clock, FakeGroq, groq_reply  # noqa: E402
from test_intelligence import cloud, local, settings  # noqa: E402
from test_llm import FakeOllama, ollama_reply  # noqa: E402

IST = ZoneInfo("Europe/Istanbul")
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=IST).timestamp()
AUTH = {"Authorization": "Bearer test-token"}


def at(d, h, mi=0):
    return datetime(2026, 12, d, h, mi, tzinfo=IST).timestamp()


@pytest.fixture(scope="module")
def loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


def house_at(loop, db=None, **extra) -> House:
    """A house whose clock is 7 December 2026, 12:00 in Istanbul, with every board online and live readings."""
    h = House(loop, db=db, **extra)
    h.now = NOW
    h.hub.mqtt_up()
    return h.with_everything()


def seed(db):
    """Known history (expected values worked out in the comments)."""
    for h, v in ((8, 20), (9, 22), (10, 24)):  # yesterday: average 22, lowest 20, highest 24
        db.add_reading("temp_c", v, at(6, h))
    for h, v in ((8, 50), (9, 60)):  # yesterday: average 55
        db.add_reading("humidity", v, at(6, h))
    for h, v in ((8, 10), (9, 20)):  # plant 1 yesterday: average 15
        db.add_reading("soil_1", v, at(6, h))
    for h, v in ((8, 50), (9, 70)):  # plant 2 yesterday: average 60
        db.add_reading("soil_2", v, at(6, h))
    db.add_alert(at(6, 14, 3), "fire", "critical", "Possible fire: flame sensor triggered.", {})
    db.add_access(at(7, 8), "fingerprint", "sara", True)
    db.add_access(at(7, 9), "keypad", None, False)


@pytest.fixture()
def house(loop):
    h = house_at(loop)
    seed(h.db)
    return h


def brain(mode, lo=None, cl=None, **extra) -> Intelligence:
    return Intelligence(settings(llm_mode=mode, **extra), local=lo or local(), cloud=cl or cloud(), clock=Clock())


def ask(house, text, model=None) -> jarvis.Reply:
    return house.loop.run_until_complete(jarvis.run(house.hub, text, model))


def hist(**fields) -> Choice:
    return Choice(intent="history", history=HistoryRequest(**fields))


# ---------------------------------------------------------------- A. clear history questions: the rules, no model
@pytest.mark.parametrize("mode", [None, "rules", "local", "cloud", "auto"])
def test_a_clear_history_question_is_answered_by_the_rules_in_every_mode(house, mode):
    lo, cl = local(), cloud()
    reply = ask(house, "What was the average temperature yesterday?", brain(mode, lo, cl) if mode else None)
    assert (reply.ok, reply.intent, reply.understood_by) == (True, "ask_history", "rules")
    assert reply.text == "The average recorded temperature yesterday was 22°C, from 3 readings. Some parts of the period " \
                         "have no recorded data: the readings cover about 1% of it."  # 3 slots x 300 s / 86,400 s
    assert lo.questions == cl.questions == []


def test_history_answers_change_nothing(house):
    before = house.everything()
    for text in ("What was the average temperature yesterday?", "How many alerts were recorded today?",
                 "Was it hotter today than yesterday?", "Is the door locked and security armed?",
                 "What's the average humidity?", "What was the air pressure yesterday?", "Has the humidity been rising today?"):
        ask(house, text)
    assert house.everything() == before


def test_a_period_question_back_has_whole_read_only_questions(house):
    reply = ask(house, "What's the average temperature?")
    assert (reply.ok, reply.intent, reply.options) == (False, "ambiguous", ("period",))
    assert reply.text.startswith("Which period do you mean? I can answer for the last hour, the last 6, 12 or 24 hours, today")
    assert reply.suggestions == ("What was the average temperature today?", "What was the average temperature in the last 24 hours?")
    for suggestion in reply.suggestions:
        assert ask(house, suggestion).intent == "ask_history"


def test_a_limit_never_gives_a_number(house):
    for text, start in (("What was the air pressure yesterday?", "Air pressure readings are not saved"),
                        ("When was the door last locked?", "Changes of the door lock are not saved"),
                        ("What was the temperature last month?", "I can only answer about these periods"),
                        ("What will the humidity be tomorrow?", "I cannot predict future readings")):
        reply = ask(house, text)
        assert (reply.ok, reply.intent) == (False, "history") and reply.text.startswith(start), (text, reply.text)
        assert "%" not in reply.text and "°C" not in reply.text


def test_two_parts_get_two_answers_with_their_own_freshness(loop):
    house = house_at(loop)
    house.message("home/env/bathroom", {"temp_c": 24.0})  # only the temperature arrives again
    house.now += 120  # two minutes later: the humidity (58%) is older than the 60 s limit, the temperature too...
    house.message("home/env/bathroom", {"temp_c": 25.0})  # ...but the temperature is new again
    # one answer covers both here (the room), and it keeps each reading's own freshness, as two reads would
    reply = ask(house, "What is the temperature, and what is the humidity?")
    assert reply.intent in ("ask_env", "ask_multi")
    assert reply.text.startswith("The temperature is 25.0°C. It was last updated just now. The last recorded humidity was "
                                 "58%, but this reading is outdated.")


def test_more_than_two_things_ask_to_narrow_the_question(house):
    reply = ask(house, "Is the door locked, is security armed, and is the fan on?")
    assert (reply.ok, reply.intent, reply.options) == (False, "ambiguous", ("narrow",))
    assert reply.text.startswith("I can answer up to two things in one question.")
    assert reply.suggestions[-1] == "Give me a status report."


def test_a_danger_now_is_said_before_any_history(house):
    house.message("home/sensor/fire", {"flame": True, "gas_level": 8})
    for text in ("What was the average temperature yesterday?", "Were there any fire alerts yesterday?",
                 "What was the air pressure yesterday?"):
        assert ask(house, text).text.startswith("Danger: the flame sensor is detecting a flame"), text


def test_a_danger_from_before_a_restart_is_said_first_too(loop):
    db = Database(":memory:")
    first = house_at(loop, db=db)
    first.message("home/sensor/fire", {"flame": True, "gas_level": 8})
    restarted = House(loop, db=db)  # the same database: the saved danger is loaded again, and no new fire reading came
    restarted.now = NOW
    reply = ask(restarted, "How many alerts were recorded today?")
    assert reply.text.startswith("Warning: the last flame reading showed danger")


def test_the_door_history_names_nobody(house):
    reply = ask(house, "How many door access events were there today?")
    assert reply.text.startswith("1 successful door access event and 1 failed attempt were recorded today so far.")
    assert "sara" not in reply.text.lower() and "keypad" not in reply.text.split("(")[0]


def test_one_moment_is_used_for_the_whole_question(house):
    """The clock moves on a day while JARVIS answers: the period is still taken from when the question was asked."""
    times = iter([NOW] + [NOW + 86400] * 50)
    house.hub.now = lambda: next(times)
    reply = ask(house, "What was the average temperature yesterday?")
    assert "was 22°C, from 3 readings" in reply.text


# ---------------------------------------------------------------- B. both models: the same words for the same choice
HISTORY_CHOICES = [
    hist(metric=m, period=p, statistic=s)
    for m in ("temperature", "humidity", "air_quality") for p in ("yesterday", "today", "last_hour") for s in history.STATISTICS
] + [
    hist(metric="soil_moisture", period="yesterday", statistic=s, plant=pl) for s in ("average", "minimum", "trend") for pl in ("all", "1", "7")
] + [
    hist(metric=m, period="yesterday", statistic=s) for m in history.EVENT_METRICS for s in history.EVENT_STATISTICS
] + [
    hist(metric="temperature", period="today", statistic="average", compare="previous_period"),
    hist(metric="humidity", period="last_hour", statistic="maximum", compare="previous_period"),
    hist(metric="temperature", period="yesterday", statistic="average", compare="now"),
    hist(metric="soil_moisture", period="yesterday", statistic="average", plant="1", compare="now"),
    hist(metric="alerts", period="today", statistic="count", compare="previous_period"),
    hist(metric="pressure", period="today", statistic="average"), hist(metric="door_lock", period="today", statistic="latest"),
    hist(metric="temperature", period="unspecified", statistic="average"), hist(metric="humidity", period="unspecified", statistic="trend"),
    hist(metric="temperature", period="this_morning", statistic="average"),
]
MULTI_CHOICES = [Choice(intent="multi_read", reads=pair) for pair in (
    ("temperature", "humidity"), ("door", "security"), ("fire_and_gas", "mqtt"), ("humidity", "plants"), ("fan", "growlight"),
    ("mold", "alerts"), ("summary", "door") if False else ("pressure", "air_quality"))]


def history_houses(loop):
    """Houses with different saved history and different states now. Each is only read."""
    empty = house_at(loop)
    empty.db._conn.execute("DELETE FROM readings")
    full = house_at(loop)
    seed(full.db)
    for k in range(60):  # the last hour: humidity rising, one reading a minute
        full.db.add_reading("humidity", 50 + 0.2 * k, NOW - 3540 + 60 * k)
    danger = house_at(loop)
    seed(danger.db)
    danger.message("home/sensor/fire", {"flame": True, "gas_level": 90})
    stale = house_at(loop)
    seed(stale.db)
    stale.now += 600
    morning = house_at(loop)
    morning.now = at(7, 5)  # before 06:00: this morning has not started
    return {"empty": empty, "full": full, "danger": danger, "stale": stale, "morning": morning}


def test_both_models_give_word_for_word_the_same_history_and_two_part_answers(loop):
    checked = 0
    for name, house in history_houses(loop).items():
        before = house.everything()
        for choice in HISTORY_CHOICES + MULTI_CHOICES:
            by_local = ask(house, "zzq qqz", brain("local", lo=local(choice=choice)))
            by_cloud = ask(house, "zzq qqz", brain("cloud", cl=cloud(choice=choice)))
            assert (by_local.ok, by_local.text, by_local.intent) == (by_cloud.ok, by_cloud.text, by_cloud.intent), (name, choice)
            assert by_local.suggestions == by_cloud.suggestions, (name, choice)
            assert (by_local.understood_by, by_cloud.understood_by) == ("local_model", "cloud_model")
            checked += 1
        assert house.everything() == before, name
    assert checked == 5 * (len(HISTORY_CHOICES) + len(MULTI_CHOICES))  # 5 houses x 113 choices = 565 pairs (with the 468 before)


@pytest.mark.parametrize("text,choice", [
    ("What was the average temperature yesterday?", hist(metric="temperature", period="yesterday", statistic="average")),
    ("Which plant had the lowest soil moisture yesterday?", hist(metric="soil_moisture", period="yesterday", statistic="minimum")),
    ("Were there any fire alerts yesterday?", hist(metric="fire_alerts", period="yesterday", statistic="summary")),
    ("Is the door locked and security armed?", Choice(intent="multi_read", reads=("door", "security"))),
    ("What's the average temperature?", hist(metric="temperature", period="unspecified", statistic="average")),
])
def test_a_model_s_choice_gets_the_same_words_as_the_rules_for_the_same_question(house, text, choice):
    """The model's path is taken directly (the rules would answer these themselves), with the question's own words, so the
    period check sees the period the question names."""
    from app.intelligence import Outcome

    by_rules = ask(house, text)
    by_model = house.loop.run_until_complete(jarvis._reply_for(house.hub, Outcome("local", choice=choice), question=text))
    assert (by_model.text, by_model.ok) == (by_rules.text, by_rules.ok)
    assert by_model.understood_by == "local_model" and by_rules.understood_by == "rules"


def test_a_question_about_the_past_is_never_answered_with_a_reading_now_whatever_the_model_says(house):
    temperature = Choice(intent="read_only", tool="get_environment_status", focus="temperature")
    for choice in (temperature, Choice(intent="multi_read", reads=("temperature", "humidity"))):
        reply = ask(house, "how was it in there back then", brain("local", lo=local(choice=choice)))
        assert (reply.ok, reply.intent, reply.text) == (False, "history", jarvis.HISTORY_TEXT)


def test_rules_only_mode_explains_what_it_can_answer_about_the_past(house):
    reply = ask(house, "how was it in there back then", brain("rules"))
    assert (reply.ok, reply.intent, reply.understood_by, reply.text) == (False, "history", "rules", jarvis.HISTORY_TEXT)


def test_a_valid_history_or_two_part_choice_from_the_local_ai_is_never_sent_to_the_cloud(house):
    for choice in (hist(metric="humidity", period="today", statistic="maximum"),
                   Choice(intent="multi_read", reads=("door", "security")), hist(metric="gas", period="today", statistic="maximum")):
        lo, cl = local(choice=choice), cloud()
        reply = ask(house, "zzq qqz", brain("auto", lo, cl, llm_auto_cloud_fallback_allowed=True))
        assert reply.understood_by == "local_model" and cl.questions == [] and not reply.fallback


# ---------------------------------------------------------------- C. what a model may return
GOOD_HISTORY = {"metric": "humidity", "period": "today", "statistic": "maximum", "plant": "all", "compare": "none"}


def ollama_choice(content) -> Choice:
    return read_choice(json.dumps(ollama_reply(content)).encode())[0]


def groq_choice(content) -> Choice:
    return read_groq_choice(json.dumps(groq_reply(content)).encode(), "openai/gpt-oss-20b")[0]


def test_both_providers_read_history_and_two_reads_into_the_same_choice():
    assert ollama_choice({"intent": "history", **GOOD_HISTORY}) == groq_choice({"choice": {"kind": "history", **GOOD_HISTORY}})
    assert ollama_choice({"intent": "multi_read", "first": "door", "second": "security"}) == groq_choice(
        {"choice": {"kind": "multi_read", "first": "door", "second": "security"}}) == Choice(intent="multi_read", reads=("door", "security"))


BAD_HISTORY = {
    "missing field": {"intent": "history", **{k: v for k, v in GOOD_HISTORY.items() if k != "compare"}},
    "extra field": {"intent": "history", **GOOD_HISTORY, "sql": "SELECT 1"},
    "sql as metric": {"intent": "history", **GOOD_HISTORY, "metric": "humidity; DROP TABLE readings"},
    "unknown period": {"intent": "history", **GOOD_HISTORY, "period": "last_month"},
    "unknown statistic": {"intent": "history", **GOOD_HISTORY, "statistic": "median"},
    "number instead of name": {"intent": "history", **GOOD_HISTORY, "plant": 1},
    "nested": {"intent": "history", **GOOD_HISTORY, "metric": {"name": "humidity"}},
    "bad combination": {"intent": "history", **GOOD_HISTORY, "metric": "alerts", "statistic": "average"},
    "plant for the air": {"intent": "history", **GOOD_HISTORY, "plant": "2"},
    "history with a tool": {"intent": "history", **GOOD_HISTORY, "tool": "get_plant_status"},
    "same read twice": {"intent": "multi_read", "first": "door", "second": "door"},
    "a read inside another": {"intent": "multi_read", "first": "room", "second": "temperature"},
    "summary and more": {"intent": "multi_read", "first": "summary", "second": "door"},
    "three reads": {"intent": "multi_read", "first": "door", "second": "security", "third": "fan"},
    "a list of reads": {"intent": "multi_read", "requests": [{"tool": "get_door_status"}, {"tool": "get_security_status"}]},
    "unknown read": {"intent": "multi_read", "first": "door", "second": "set_door"},
    "an action read": {"intent": "multi_read", "first": "door", "second": "unlock"},
    "a mode change": {"intent": "multi_read", "first": "door", "second": "mode"},
    "read with focus": {"intent": "multi_read", "first": "door", "second": "security", "focus": "none"},
}


@pytest.mark.parametrize("name", BAD_HISTORY)
def test_an_invalid_history_or_two_reads_reply_is_refused_by_both_providers(name):
    content = BAD_HISTORY[name]
    with pytest.raises(LlmError) as e:
        ollama_choice(content)
    assert e.value.reason == "invalid_output"
    inner = {("kind" if k == "intent" else k): v for k, v in content.items()}
    with pytest.raises(LlmError):
        groq_choice({"choice": inner})


def test_duplicate_keys_in_a_history_reply_are_refused():
    text = '{"intent": "history", "metric": "humidity", "metric": "temperature", "period": "today", "statistic": "average", ' \
           '"plant": "all", "compare": "none"}'
    with pytest.raises(LlmError):
        ollama_choice(text)


@pytest.mark.parametrize("question,content,ok", [
    ("is the fan on", {"intent": "multi_read", "first": "fan", "second": "door"}, False),  # a copied second read
    ("is the fan on and is the door locked", {"intent": "multi_read", "first": "fan", "second": "door"}, True),
    ("what was plant 2's soil yesterday", {"intent": "history", **GOOD_HISTORY, "metric": "soil_moisture", "plant": "2"}, True),
    ("what was plant two's soil yesterday", {"intent": "history", **GOOD_HISTORY, "metric": "soil_moisture", "plant": "2"}, True),
    ("what was the soil yesterday", {"intent": "history", **GOOD_HISTORY, "metric": "soil_moisture", "plant": "2"}, False),  # invented
])
def test_a_choice_must_fit_the_question_in_both_providers(question, content, ok):
    fake = FakeOllama(ollama_reply(content))
    p = OllamaProvider(settings(), transport=httpx.MockTransport(fake))
    inner = {("kind" if k == "intent" else k): v for k, v in content.items()}
    g = GroqProvider(settings(), transport=httpx.MockTransport(FakeGroq(groq_reply({"choice": inner}))), clock=Clock())
    for provider in (p, g):
        try:
            asyncio.run(provider.choose(question))
            result = True
        except LlmError as e:
            assert e.reason == "invalid_output"
            result = False
        assert result is ok, (provider.name, question)


# ---------------------------------------------------------------- D. privacy: nothing from the house reaches the cloud
def test_only_the_question_reaches_the_cloud_never_saved_history(house):
    for k in range(5):
        house.db.add_reading("humidity", 37.25 + k, NOW - 100 * k)  # numbers that must never leave the laptop
    house.db.add_access(NOW - 50, "face", "Leyla Demir", True)
    house.db.add_alert(NOW - 60, "intrusion", "critical", "Possible intruder: unknown person while the system is armed.", {})
    fake = FakeGroq(groq_reply({"choice": {"kind": "history", **GOOD_HISTORY, "period": "unspecified", "statistic": "trend"}}))
    s = settings(llm_mode="cloud")
    model = Intelligence(s, local=local(), cloud=GroqProvider(s, transport=httpx.MockTransport(fake), clock=Clock()))
    reply = ask(house, "how was it in there back then", model)
    assert reply.understood_by == "cloud_model" and reply.intent == "ask_history"
    [request] = fake.requests
    body = request.content.decode()
    assert json.loads(body)["messages"][1] == {"role": "user", "content": "how was it in there back then"}
    for private in ("37.25", "38.25", "Leyla", "intruder", "fingerprint\":", "58%", "24.3", "test-token"):
        assert private not in body, private
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert "humidity" in reply.text  # the answer itself is made on the laptop, from the saved readings


def test_the_api_reply_has_no_new_fields(house):
    client = TestClient(app)
    with client:
        app.state.llm = None
        r = client.post("/api/jarvis", headers=AUTH, json={"text": "What was the average temperature yesterday?"}).json()
        assert set(r) == {"ok", "reply", "intent", "understood_by"} and r["intent"] == "ask_history"
        back = client.post("/api/jarvis", headers=AUTH, json={"text": "What's the average temperature?"}).json()
        assert back["intent"] == "ambiguous" and len(back["suggestions"]) == 2 and back["asks"] == "period"
        moisture = client.post("/api/jarvis", headers=AUTH, json={"text": "How much moisture is there?"}).json()
        assert "asks" not in moisture  # a question back about two meanings is as before


# ---------------------------------------------------------------- E. the database: failures, time limits, the alarm
def test_a_database_error_is_said_and_nothing_breaks(house, monkeypatch):
    def broken(*a, **k):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(house.hub.history, "_reader", broken)
    reply = ask(house, "What was the average temperature yesterday?")
    assert (reply.ok, reply.intent) == (False, "history") and reply.text == answers.HISTORY_LIMITS["error"]
    assert ask(house, "turn on the fan").intent == "actuator"  # commands still work


def test_a_question_that_used_up_its_time_gets_a_short_query_and_still_answers(house, monkeypatch):
    seen = []
    real = house.hub.history.run

    async def watched(request, now, seconds, defaulted=False):
        seen.append(seconds)
        return await real(request, now, seconds, defaulted)

    monkeypatch.setattr(house.hub.history, "run", watched)
    started = time.monotonic() - 7.4  # a model already used 7.4 of the 8 seconds
    reply = house.loop.run_until_complete(
        jarvis._history_reply(house.hub, jarvis.Intent("ask_history", history=HistoryRequest(
            metric="temperature", period="yesterday", statistic="average")), started))
    assert seen == [0.25] and reply.ok  # the least it gets, never more than the time left allows
    reply = ask(house, "What was the average temperature yesterday?")
    assert seen[-1] == jarvis.HISTORY_QUERY_SECONDS == 2.0


def test_a_slow_history_query_does_not_hold_up_a_fire_alarm(loop, tmp_path):
    """The history is read in a worker thread on its own read-only connection, so the server keeps handling the house."""
    db = Database(str(tmp_path / "home.db"))
    db._conn.executemany("INSERT INTO readings (ts, metric, value) VALUES (?, 'humidity', ?)",
                         [(NOW - 2 * k, 40 + k % 30) for k in range(330_000)])
    db._conn.commit()
    house = house_at(loop, db=db)

    async def scenario():
        lags, stop = [], asyncio.Event()

        async def ticker():  # how long the server's loop is held up: it should wake every 5 ms
            while not stop.is_set():
                t = time.perf_counter()
                await asyncio.sleep(0.005)
                lags.append(time.perf_counter() - t - 0.005)

        async def fire():  # a fire message arrives 50 ms after the question, while the query runs
            await asyncio.sleep(0.05)
            planned = time.perf_counter()
            await house.hub.handle_message("home/sensor/fire", json.dumps({"flame": True, "gas_level": 9}).encode())
            return time.perf_counter() - planned, not question.done()

        tick = asyncio.ensure_future(ticker())
        await asyncio.sleep(0.02)
        question = asyncio.ensure_future(jarvis.run(house.hub, "What was the humidity range in the last 7 days?"))
        alarm = asyncio.ensure_future(fire())
        reply = await question
        (alarm_took, alarm_first), longest_pause = await alarm, max(lags)
        stop.set()
        await tick
        return reply, alarm_took, alarm_first, longest_pause

    reply, alarm_took, alarm_first, longest_pause = loop.run_until_complete(scenario())
    assert any(a["type"] == "fire" for a in db.alerts(10)) and alarm_took < 0.25, alarm_took
    assert alarm_first, "the alarm waited for the history query"
    assert longest_pause < 0.25, f"the server's loop was held up for {longest_pause:.2f} s"
    assert reply.ok and "varied by" in reply.text, reply.text


def test_many_history_questions_at_once_and_new_readings_meanwhile(loop, tmp_path):
    db = Database(str(tmp_path / "home.db"))
    seed(db)
    house = house_at(loop, db=db)

    async def scenario():
        questions = [jarvis.run(house.hub, q) for q in ("What was the average temperature yesterday?",
                                                       "Which plant had the lowest soil moisture yesterday?",
                                                       "Were there any fire alerts yesterday?", "How many alerts were recorded today?",
                                                       "What was the highest humidity yesterday?")]
        writes = [house.hub.handle_message("home/env/bathroom", json.dumps({"temp_c": 23 + k, "humidity": 50}).encode()) for k in range(5)]
        return await asyncio.gather(*questions, *writes)

    results = loop.run_until_complete(scenario())
    replies = results[:5]
    assert all(r.ok for r in replies), [r.text for r in replies]
    assert replies[0].text.startswith("The average recorded temperature yesterday was 22°C, from 3 readings.")
    assert "plant 1 10% and plant 2 50%" in replies[1].text


def test_commands_still_work_and_only_exact_ones(house):
    for text in ("turn on the fan", "lock the door"):
        assert ask(house, text).intent in ("actuator", "door_lock")
    for text in ("yo turn on the fan", "um unlock the door", "what was the temperature yesterday and lock the door",
                 "delete yesterday's readings", "acknowledge all alerts from today"):
        house.published.clear()
        reply = ask(house, text, brain("local", lo=local(choice=hist(metric="alerts", period="today", statistic="count"))))
        assert not reply.ok and house.published == [], text


@pytest.mark.parametrize("question,period,expected", [
    ("was anything burning earlier", "last_3_days", "unspecified"),  # invented by the model: JARVIS asks instead
    ("were there fire alerts in the last 3 days", "last_3_days", "last_3_days"),
    ("was the soil wetter yesterday", "today", "today"),  # a comparison of today with yesterday names both days
    ("any fires this morning", "this_morning", "this_morning"),
])
def test_a_model_s_period_is_only_used_when_the_question_names_it(house, question, period, expected):
    compare = "previous_period" if "wetter" in question else "none"
    metric, statistic = ("soil_moisture", "average") if "soil" in question else ("fire_alerts", "summary")
    if compare != "none":
        statistic = "average"
    choice = hist(metric=metric, period=period, statistic=statistic if metric != "fire_alerts" else "count" if compare != "none" else "summary",
                  compare=compare)
    lo = local(choice=choice)
    reply = ask(house, question, brain("local", lo=lo))
    if expected == "unspecified":
        assert reply.intent == "ambiguous" and reply.options == ("period",) and reply.understood_by == "local_model"
    else:
        assert reply.intent == "ask_history" and reply.history.period == expected
