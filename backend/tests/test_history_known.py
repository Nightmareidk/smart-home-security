"""Stage 2.3.6: the history with known answers (tools/seed_history.py --known), asked through JARVIS.

The expected sentences were written by hand from the rows in seed_history.known_rows (see KNOWN_ANSWERS and the comments
here), never with JARVIS's code. The same history is used for the manual checks in docs/JARVIS_HISTORY.md.
"""
import asyncio
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app import jarvis
from app.db import Database
from house import House

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import seed_history  # noqa: E402

IST = ZoneInfo("Europe/Istanbul")
NOW = datetime(2026, 12, 7, 15, 0, tzinfo=IST).timestamp()  # 15:00: today has 181 five-minute marks (00:00 to 15:00)


@pytest.fixture(scope="module")
def house():
    loop = asyncio.new_event_loop()
    db = Database(":memory:")
    rows, alerts, access = seed_history.known_rows(NOW, IST)
    db._conn.executemany("INSERT INTO readings (ts, metric, value) VALUES (?, ?, ?)", rows)
    db._conn.executemany("INSERT INTO alerts (ts, type, severity, message, data, acknowledged) VALUES (?, ?, ?, ?, '{}', ?)", alerts)
    db._conn.executemany("INSERT INTO access_log (ts, method, user, success) VALUES (?, ?, ?, ?)", access)
    db._conn.commit()
    h = House(loop, db=db)  # no live readings: they would be saved as history too
    h.now = NOW
    h.hub.mqtt_up()
    yield h
    loop.close()


def say(house, text):
    return house.loop.run_until_complete(jarvis.run(house.hub, text)).text


@pytest.mark.parametrize("question,expected", [
    ("What was the average temperature yesterday?", "The average recorded temperature yesterday was 22°C, from 288 readings."),
    ("What was the lowest temperature yesterday?", "The lowest recorded temperature yesterday was 20°C, from 288 readings. "
     "That value was recorded 96 times, first at 00:00 yesterday and last at 23:45 yesterday."),
    ("What was the highest temperature yesterday?", "The highest recorded temperature yesterday was 24°C, from 288 readings. "
     "That value was recorded 96 times, first at 00:10 yesterday and last at 23:55 yesterday."),
    ("How much did the temperature vary yesterday?", "The recorded temperature yesterday varied by 4°C, from 20°C to 24°C, "
     "across 288 readings."),
    ("What was the last temperature recorded yesterday?", "The last temperature recorded yesterday was 24°C, at 23:55 yesterday."),
    ("How many temperature readings were saved yesterday?", "288 temperature readings were saved yesterday."),
    ("What was the average humidity yesterday?", "The average recorded humidity yesterday was 55%, from 288 readings."),
    ("What was the average air quality yesterday?", "The average recorded air quality yesterday was 80 out of 100, from 288 readings."),
    ("Was it warmer yesterday than the day before?", "The average recorded temperature yesterday was 22°C, from 288 readings. "
     "The day before yesterday (the whole day) it was 18°C, from 288 readings. That is 4°C higher yesterday."),
    ("Was it hotter today than yesterday?", "The average recorded temperature today so far was 25°C, from 181 readings. "
     "Yesterday (the whole day) it was 22°C, from 288 readings. That is 3°C higher today so far. Today is not over yet, so "
     "this can still change."),
    ("What was the average soil moisture of each plant yesterday?", "Yesterday, the average recorded soil moisture of each "
     "plant: plant 1 30% and plant 2 60%."),
    ("Which plant had the lowest soil moisture yesterday?", "Yesterday, the lowest recorded soil moisture of each plant: "
     "plant 1 30% and plant 2 60%. Plant 1 had the lowest (30%)."),
    ("Has the humidity been rising in the last hour?", "The recorded humidity rose in the last hour, by about 11.8 percentage "
     "points (from about 50% to 61.8%)."),
    ("What was today's highest humidity?", "The highest recorded humidity today so far was 61.8%, at 15:00, from"),
    ("Is Plant 1's soil moisture decreasing?", "The recorded soil moisture for plant 1 fell in the last 6 hours, by about 8.9 "
     "percentage points (from about 30% to 21.1%). You did not name a period, so I used the last 6 hours."),
    ("Has temperature been falling during the last hour?", "The recorded temperature stayed about stable in the last hour "
     "(a change of 0°C)."),
    ("Were there any fire alerts yesterday?", "1 fire alert was recorded yesterday, and it was critical. The last one was at "
     "14:00 yesterday: Possible fire: flame sensor triggered. It has been acknowledged."),
    ("Were there mold warnings in the last seven days?", "1 mold warning was recorded in the last 7 days."),
    ("How many alerts were recorded yesterday?", "4 alerts were recorded yesterday, 1 of them critical."),
    ("How many alerts were recorded today?", "1 alert was recorded today so far."),
    ("How many door access events were there yesterday?", "2 successful door access events and 1 failed attempt were "
     "recorded yesterday."),
    ("Were there any access events today?", "1 successful door access event and 1 failed attempt were recorded today so far."),
    ("What was the air pressure yesterday?", "Air pressure readings are not saved"),
    ("When was the door last locked?", "Changes of the door lock are not saved"),
    ("What's the average temperature?", "Which period do you mean?"),
])
def test_the_known_history_gives_the_hand_calculated_answers(house, question, expected):
    assert say(house, question).startswith(expected), say(house, question)


def test_no_name_from_the_door_log_is_ever_said(house):
    for question in ("Were there any access events today?", "How many door access events were there yesterday?",
                     "When did someone last get in through the door?"):
        assert "demo-user" not in say(house, question)


def test_every_question_the_tool_prints_is_answered_by_the_rules(house):
    for question, _ in seed_history.KNOWN_ANSWERS:
        reply = house.loop.run_until_complete(jarvis.run(house.hub, question))
        assert reply.understood_by == "rules" and reply.intent in ("ask_history", "history", "ambiguous"), (question, reply)
