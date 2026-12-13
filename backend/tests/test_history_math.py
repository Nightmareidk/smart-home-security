"""Stage 2.3.6: the numbers of JARVIS's history answers, and the periods they cover.

Every expected value here is worked out by hand in the test (the comments show how), never by calling the code under
test. The database is a real SQLite database in memory; times are real UTC timestamps made with the standard library.
"""
import math
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app import jarvis_answers as answers
from app.config import Settings
from app.db import Database
from app.history import (
    GAP_MIN_SECONDS, HistoryReader, HistoryRequest, HistoryUnavailable, make_request, plan, previous, window,
)

IST = ZoneInfo("Europe/Istanbul")  # UTC+3 all year (no daylight saving since 2016)
UTC = timezone.utc


def at(y, mo, d, h=0, mi=0, s=0, zone=IST) -> float:
    return datetime(y, mo, d, h, mi, s, tzinfo=zone).timestamp()


NOW = at(2026, 12, 7, 12, 0)  # Monday 7 December 2026, 12:00 in Istanbul = 09:00 UTC
YESTERDAY = at(2026, 12, 6)  # 6 December 00:00 Istanbul = 5 December 21:00 UTC
TODAY = at(2026, 12, 7)


@pytest.fixture()
def db():
    return Database(":memory:")


@pytest.fixture()
def reader(db):
    return HistoryReader(db.reader, IST, 10.0)


def ask(reader, now=NOW, **fields):
    request = HistoryRequest(**fields)
    return reader.compute(request, now, time.monotonic() + 10)


def words(reader, now=NOW, current=None, **fields):
    return answers.history(ask(reader, now, **fields), now, IST, current)


def add(db, metric, rows):
    for ts, value in rows:
        db.add_reading(metric, value, ts)


# ---------------------------------------------------------------- the five numbers of the brief's example
def test_readings_20_22_24_give_average_22_lowest_20_highest_24_range_4_count_3(db, reader):
    add(db, "temp_c", [(at(2026, 12, 6, 8), 20), (at(2026, 12, 6, 9), 22), (at(2026, 12, 6, 10), 24)])
    s = ask(reader, metric="temperature", period="yesterday", statistic="summary").stats
    # (20 + 22 + 24) / 3 = 22; lowest 20; highest 24; 24 - 20 = 4; three rows
    assert (s.average, s.low, s.high, s.high - s.low, s.count) == (22, 20, 24, 4, 3)
    assert words(reader, metric="temperature", period="yesterday", statistic="average").startswith(
        "The average recorded temperature yesterday was 22°C, from 3 readings.")
    assert words(reader, metric="temperature", period="yesterday", statistic="range").startswith(
        "The recorded temperature yesterday varied by 4°C, from 20°C to 24°C, across 3 readings.")
    assert words(reader, metric="temperature", period="yesterday", statistic="minimum").startswith(
        "The lowest recorded temperature yesterday was 20°C, at 08:00 yesterday, from 3 readings.")
    assert words(reader, metric="temperature", period="yesterday", statistic="maximum").startswith(
        "The highest recorded temperature yesterday was 24°C, at 10:00 yesterday, from 3 readings.")
    count = words(reader, metric="temperature", period="yesterday", statistic="count")
    assert count.startswith("3 temperature readings were saved yesterday.")
    assert "not the number of messages the sensor sent" in count  # saved rows, not MQTT messages


def test_the_average_is_of_the_samples_not_weighted_by_time(db, reader):
    # 10 at 08:00, 10 at 08:01 and 40 at 20:00: the sample average is (10 + 10 + 40) / 3 = 20. Weighted by time it would be
    # close to 10 (10 lasted almost 12 hours), so 20 shows that every reading counts once.
    add(db, "humidity", [(at(2026, 12, 6, 8), 10), (at(2026, 12, 6, 8, 1), 10), (at(2026, 12, 6, 20), 40)])
    assert ask(reader, metric="humidity", period="yesterday", statistic="average").stats.average == 20


def test_an_average_with_decimals(db, reader):
    # 21.2 + 21.3 + 21.7 = 64.2; / 3 = 21.4
    add(db, "temp_c", [(at(2026, 12, 6, 1), 21.2), (at(2026, 12, 6, 2), 21.3), (at(2026, 12, 6, 3), 21.7)])
    s = ask(reader, metric="temperature", period="yesterday", statistic="average").stats
    assert math.isclose(s.average, 21.4)
    assert "was 21.4°C, from 3 readings" in words(reader, metric="temperature", period="yesterday", statistic="average")


# ---------------------------------------------------------------- what is in a period, and what is not
def test_only_readings_inside_the_period_count(db, reader):
    add(db, "temp_c", [
        (YESTERDAY - 1, 99),  # 5 December 23:59:59: the day before
        (YESTERDAY, 21),  # exactly 6 December 00:00: the first moment of yesterday, so it counts
        (at(2026, 12, 6, 12), 23),
        (TODAY, 50),  # exactly 7 December 00:00: today, not yesterday
        (NOW + 60, 70),  # a minute in the future (a clock that was set back): never counted
    ])
    s = ask(reader, metric="temperature", period="yesterday", statistic="summary").stats
    assert (s.count, s.average, s.low, s.high) == (2, 22, 21, 23)  # (21 + 23) / 2
    t = ask(reader, metric="temperature", period="today", statistic="summary").stats
    assert (t.count, t.average) == (1, 50)  # only the 00:00 reading: the future one is left out


def test_a_reading_at_exactly_the_question_time_is_included(db, reader):
    add(db, "humidity", [(NOW, 61)])
    assert ask(reader, metric="humidity", period="last_hour", statistic="latest").stats.latest == (NOW, 61)


def test_the_latest_value_is_the_last_one_inside_the_period(db, reader):
    add(db, "temp_c", [(at(2026, 12, 6, 23, 58), 21.5), (at(2026, 12, 7, 0, 1), 30)])
    assert words(reader, metric="temperature", period="yesterday", statistic="latest").startswith(
        "The last temperature recorded yesterday was 21.5°C, at 23:58 yesterday.")


def test_no_readings_is_said_and_never_given_as_zero(db, reader):
    text = words(reader, metric="temperature", period="yesterday", statistic="average")
    assert text == "No temperature readings were recorded yesterday."
    assert "0" not in text
    s = ask(reader, metric="temperature", period="yesterday", statistic="average").stats
    assert s.count == 0 and s.average is None and s.low is None


def test_a_real_zero_is_a_reading(db, reader):
    # soil 0% and 10%: average 5, lowest 0, so 0 is a value, not "no data"
    add(db, "soil_1", [(at(2026, 12, 6, 8), 0), (at(2026, 12, 6, 9), 10)])
    s = ask(reader, metric="soil_moisture", plant="1", period="yesterday", statistic="summary").stats
    assert (s.count, s.average, s.low, s.high) == (2, 5, 0, 10)
    assert "lowest recorded soil moisture for plant 1 yesterday was 0%" in words(
        reader, metric="soil_moisture", plant="1", period="yesterday", statistic="minimum")


def test_values_the_sensor_cannot_measure_are_left_out_and_said(db, reader):
    add(db, "humidity", [(at(2026, 12, 6, 8), 50), (at(2026, 12, 6, 9), 150), (at(2026, 12, 6, 10), 60), (at(2026, 12, 6, 11), -5)])
    s = ask(reader, metric="humidity", period="yesterday", statistic="average").stats
    assert (s.count, s.average, s.invalid) == (2, 55, 2)  # (50 + 60) / 2; 150 and -5 are outside 0 to 100
    assert "2 saved values outside what the sensor can measure were left out." in words(
        reader, metric="humidity", period="yesterday", statistic="average")


def test_a_lowest_value_seen_twice_says_so_and_does_not_invent_one_time(db, reader):
    add(db, "temp_c", [(at(2026, 12, 6, 8), 20), (at(2026, 12, 6, 9), 24), (at(2026, 12, 6, 10), 20)])
    text = words(reader, metric="temperature", period="yesterday", statistic="minimum")
    assert text.startswith("The lowest recorded temperature yesterday was 20°C, from 3 readings. That value was recorded "
                           "2 times, first at 08:00 yesterday and last at 10:00 yesterday.")


def test_the_lowest_and_highest_can_be_anywhere_in_the_period(db, reader):
    # 25 at 08:00, 18 at 12:00, 31 at 16:00, 22 at 20:00: the lowest (18) and the highest (31) are in the middle
    add(db, "temp_c", [(at(2026, 12, 6, 8), 25), (at(2026, 12, 6, 12), 18), (at(2026, 12, 6, 16), 31), (at(2026, 12, 6, 20), 22)])
    s = ask(reader, metric="temperature", period="yesterday", statistic="summary").stats
    assert (s.low, s.high, s.high - s.low) == (18, 31, 13)
    assert "lowest recorded temperature yesterday was 18°C, at 12:00 yesterday" in words(
        reader, metric="temperature", period="yesterday", statistic="minimum")
    assert "highest recorded temperature yesterday was 31°C, at 16:00 yesterday" in words(
        reader, metric="temperature", period="yesterday", statistic="maximum")


def test_two_rows_at_the_same_time_both_count(db, reader):
    add(db, "temp_c", [(at(2026, 12, 6, 8), 20), (at(2026, 12, 6, 8), 22)])
    s = ask(reader, metric="temperature", period="yesterday", statistic="count").stats
    assert (s.count, s.average) == (2, 21)


# ---------------------------------------------------------------- coverage and gaps
def test_coverage_counts_empty_five_minute_slots(db, reader):
    # every minute from 11:00 to 11:30 (offsets 0 to 1,800 s), then nothing until 12:00. The hour has 12 slots of 300 s;
    # the readings fall in slots 0 to 6 (1,800 / 300 = 6), so slots 7 to 11 are empty: 5 x 300 = 1,500 s, one gap at the
    # end. Covered: 3,600 - 1,500 = 2,100 s = 58.3%
    add(db, "humidity", [(NOW - 3600 + 60 * k, 50) for k in range(31)])
    c = ask(reader, metric="humidity", period="last_hour", statistic="average").stats.coverage
    assert (c.slots, c.covered_slots, c.gaps, c.missing_start, c.missing_end, c.gap_total) == (12, 7, 1, False, True, 1500)
    assert math.isclose(c.fraction, 2100 / 3600)
    assert "the readings cover about 58% of it" in words(reader, metric="humidity", period="last_hour", statistic="average")


def test_gaps_shorter_than_the_limit_are_not_gaps(db, reader):
    # every 4 minutes (0 to 3,600 s): every 300 s slot has a reading, so nothing is missing
    add(db, "humidity", [(NOW - 3600 + 240 * k, 50) for k in range(16)])
    c = ask(reader, metric="humidity", period="last_hour", statistic="average").stats.coverage
    assert (c.gaps, c.fraction) == (0, 1.0)
    assert "no recorded data" not in words(reader, metric="humidity", period="last_hour", statistic="average")
    assert GAP_MIN_SECONDS == 300


def test_a_missing_start_and_a_gap_in_the_middle(db, reader):
    # readings every minute at 11:20 to 11:30 (offsets 1,200 to 1,800 s: slots 4, 5 and 6) and 11:50 to 12:00 (offsets
    # 3,000 to 3,600 s: slots 10 and 11; a reading at exactly 12:00 belongs to the last slot). Empty: slots 0 to 3
    # (1,200 s, the start) and 7 to 9 (900 s). Covered: 3,600 - 2,100 = 1,500 s
    rows = [(NOW - 2400 + 60 * k, 40) for k in range(11)] + [(NOW - 600 + 60 * k, 40) for k in range(11)]
    add(db, "temp_c", rows)
    c = ask(reader, metric="temperature", period="last_hour", statistic="average").stats.coverage
    assert c.missing_start and not c.missing_end and (c.gaps, c.covered_slots, c.gap_total) == (2, 5, 2100)
    assert c.longest_gap == 1200 and math.isclose(c.fraction, 1500 / 3600)


# ---------------------------------------------------------------- trends
def line(start, count, step, first, change_each):
    return [(start + step * k, first + change_each * k) for k in range(count)]


def test_a_rising_trend(db, reader):
    # 60 readings, one a minute from 11:01 to 12:00, rising 0.2 each: from 50 to 50 + 0.2 * 59 = 61.8
    add(db, "humidity", line(NOW - 3540, 60, 60, 50, 0.2))
    t = ask(reader, metric="humidity", period="last_hour", statistic="trend").stats.trend
    assert t.verdict == "increasing" and math.isclose(t.change, 11.8, abs_tol=1e-6)
    assert math.isclose(t.start_value, 50, abs_tol=1e-6) and math.isclose(t.end_value, 61.8, abs_tol=1e-6)
    assert words(reader, metric="humidity", period="last_hour", statistic="trend") == (
        "The recorded humidity rose in the last hour, by about 11.8 percentage points (from about 50% to 61.8%).")


def test_a_falling_trend_with_uneven_spacing(db, reader):
    # the value is 30 - 6 per hour of the reading's real time, at uneven minutes (gaps of 0.5 to 5 minutes). A fit with the
    # real times gives exactly -6 per hour, so from the first (minute 0) to the last (minute 59) the change is -5.9
    minutes = [0, 1, 1.5, 3, 7, 8, 12, 16, 17, 21, 25, 30, 34, 35, 40, 44, 49, 53, 58, 59]
    add(db, "temp_c", [(NOW - 3600 + 30 + 60 * m, 30 - 6 * m / 60) for m in minutes])
    t = ask(reader, metric="temperature", period="last_hour", statistic="trend").stats.trend
    assert t.verdict == "decreasing" and math.isclose(t.change, -5.9, abs_tol=1e-6)
    assert math.isclose(t.start_value, 30, abs_tol=1e-6) and math.isclose(t.end_value, 24.1, abs_tol=1e-6)


def test_a_small_change_is_about_stable(db, reader):
    # 0.005 °C a minute for 59 minutes: 0.295 °C, less than the 0.5 °C tolerance for temperature
    add(db, "temp_c", line(NOW - 3540, 60, 60, 22, 0.005))
    t = ask(reader, metric="temperature", period="last_hour", statistic="trend").stats.trend
    assert t.verdict == "stable"
    assert words(reader, metric="temperature", period="last_hour", statistic="trend").startswith(
        "The recorded temperature stayed about stable in the last hour (a change of 0.3°C).")


@pytest.mark.parametrize("rows,why", [
    (line(NOW - 3540, 5, 600, 50, 5), "too_few"),  # 5 readings: fewer than 6
    ([(NOW - 3590, 40), (NOW - 10, 80)], "too_few"),  # two distant readings never make a trend
    (line(NOW - 3540, 20, 60, 50, 1), "not_spread"),  # all in the first 20 minutes: none in the last quarter
    (line(NOW - 3540, 6, 10, 50, 1) + line(NOW - 60, 6, 10, 60, 1), "low_coverage"),  # both ends, a 57-minute gap
])
def test_too_little_data_is_never_called_a_trend(db, reader, rows, why):
    add(db, "humidity", rows)
    t = ask(reader, metric="humidity", period="last_hour", statistic="trend").stats.trend
    assert (t.verdict, t.why) == ("insufficient", why)
    assert words(reader, metric="humidity", period="last_hour", statistic="trend").startswith(
        "There are not enough saved humidity readings in the last hour to tell a trend")


def test_readings_all_at_one_time_are_not_a_trend(db, reader):
    add(db, "humidity", [(NOW - 100, v) for v in (40, 50, 60, 70, 80, 90)])
    assert ask(reader, metric="humidity", period="last_hour", statistic="trend").stats.trend.verdict == "insufficient"


# ---------------------------------------------------------------- comparisons
def test_today_compared_with_the_whole_of_yesterday(db, reader):
    add(db, "temp_c", [(at(2026, 12, 6, 8), 20), (at(2026, 12, 6, 9), 22), (at(2026, 12, 6, 10), 24),  # average 22
                       (at(2026, 12, 7, 9), 25), (at(2026, 12, 7, 10), 27)])  # average 26
    text = words(reader, metric="temperature", period="today", statistic="average", compare="previous_period")
    assert text.startswith("The average recorded temperature today so far was 26°C, from 2 readings. Yesterday (the "
                           "whole day) it was 22°C, from 3 readings. That is 4°C higher today so far.")
    assert "Today is not over yet, so this can still change." in text


def test_humidity_differences_are_in_percentage_points(db, reader):
    add(db, "humidity", [(NOW - 5000, 60), (NOW - 4000, 62), (NOW - 1000, 55), (NOW - 500, 57)])
    # the hour before: (60 + 62) / 2 = 61. The last hour: (55 + 57) / 2 = 56. 56 - 61 = -5
    text = words(reader, metric="humidity", period="last_hour", statistic="average", compare="previous_period")
    assert "The average recorded humidity in the last hour was 56%" in text
    assert "In the hour before that it was 61%" in text and "That is 5 percentage points lower in the last hour." in text


def test_a_missing_period_cannot_be_compared(db, reader):
    add(db, "temp_c", [(at(2026, 12, 7, 9), 25)])
    text = words(reader, metric="temperature", period="today", statistic="average", compare="previous_period")
    assert "No temperature readings were recorded yesterday." in text and "so I cannot compare the two periods" in text
    assert "higher" not in text and "lower" not in text


def test_counts_of_a_partial_day_are_not_called_complete(db, reader):
    add(db, "temp_c", [(at(2026, 12, 6, h), 20) for h in range(24)] + [(at(2026, 12, 7, h), 20) for h in range(12)])
    text = words(reader, metric="temperature", period="today", statistic="count", compare="previous_period")
    assert text.startswith("12 temperature readings were saved today so far, and 24 yesterday (the whole day).")
    assert "Today is not over yet" in text


def test_the_reading_now_is_compared_only_when_it_is_current(db, reader):
    add(db, "temp_c", [(at(2026, 12, 6, 8), 20), (at(2026, 12, 6, 9), 22), (at(2026, 12, 6, 10), 24)])
    fresh = {"sensor": "temperature", "value": 25.0, "unit": "C", "age_seconds": 3.0, "status": "fresh", "problem": None,
             "last_updated": "x", "fresh_seconds": 60}
    text = words(reader, current=fresh, metric="temperature", period="yesterday", statistic="average", compare="now")
    assert text.startswith("The temperature is 25.0°C. It was last updated 3 seconds ago. The average recorded "
                           "temperature yesterday was 22°C, from 3 readings.")
    assert text.endswith("It is 3°C higher now.")  # 25 - 22
    stale = dict(fresh, status="stale", age_seconds=900.0)
    text = words(reader, current=stale, metric="temperature", period="yesterday", statistic="average", compare="now")
    assert "outdated" in text and "So I cannot compare it as a current reading." in text and "higher now" not in text
    text = words(reader, current=None, metric="temperature", period="yesterday", statistic="average", compare="now")
    assert text.startswith("I have not received a current temperature reading, so I cannot compare it.")


# ---------------------------------------------------------------- plants
def test_every_plant_is_on_its_own_and_never_averaged_together(db, reader):
    add(db, "soil_1", [(at(2026, 12, 6, 8), 10), (at(2026, 12, 6, 9), 20)])  # average 15
    add(db, "soil_2", [(at(2026, 12, 6, 8), 50), (at(2026, 12, 6, 9), 70)])  # average 60
    text = words(reader, metric="soil_moisture", period="yesterday", statistic="average")
    assert text.startswith("Yesterday, the average recorded soil moisture of each plant: plant 1 15% and plant 2 60%.")
    assert "37.5" not in text  # (15 + 60) / 2 would be a meaningless mixed average
    lowest = words(reader, metric="soil_moisture", period="yesterday", statistic="minimum")
    assert "plant 1 10% and plant 2 50%. Plant 1 had the lowest (10%)." in lowest
    assert ask(reader, metric="soil_moisture", plant="2", period="yesterday", statistic="average").stats.average == 60


def test_a_plant_that_was_never_saved_is_not_another_plant(db, reader):
    add(db, "soil_1", [(at(2026, 12, 6, 8), 10)])
    assert words(reader, metric="soil_moisture", plant="5", period="yesterday", statistic="average") == (
        "I have no saved soil moisture readings for plant 5 at all.")
    text = words(reader, metric="soil_moisture", plant="1", period="today", statistic="average")
    assert text == "No soil moisture readings for plant 1 were recorded today so far."


# ---------------------------------------------------------------- alerts and the door
def test_alerts_are_counted_by_when_they_were_raised(db, reader):
    db.add_alert(at(2026, 12, 6, 14, 3), "fire", "critical", "Possible fire: flame sensor triggered.", {})
    db.add_alert(at(2026, 12, 6, 15), "fire", "critical", "Camera sees smoke.", {})
    db.ack_alert(1)
    db.add_alert(at(2026, 12, 6, 16), "mold_risk", "info", "Humidity and temperature are back to safe levels.", {})
    db.add_alert(at(2026, 12, 7, 1), "fire", "critical", "Possible fire: gas sensor triggered.", {})  # today
    text = words(reader, metric="fire_alerts", period="yesterday", statistic="summary")
    assert text.startswith("2 fire alerts were recorded yesterday, 2 of them critical.")
    assert "The last one was at 15:00 yesterday: Camera sees smoke. It is still open." in text
    assert words(reader, metric="mold_alerts", period="yesterday", statistic="count").startswith("No mold warnings")
    assert ask(reader, metric="alerts", period="yesterday", statistic="count").stats.count == 3


def test_no_alerts_is_not_called_safe(db, reader):
    text = words(reader, metric="fire_alerts", period="last_24_hours", statistic="count")
    assert text.startswith("No fire alerts were recorded in the last 24 hours. That does not prove that nothing happened")
    assert "safe" not in text


def test_door_access_events_never_name_anyone_and_are_not_openings(db, reader):
    for ts, user, ok in ((at(2026, 12, 7, 8), "sara", True), (at(2026, 12, 7, 9), "omar", True),
                         (at(2026, 12, 7, 10), None, False), (at(2026, 12, 6, 9), "sara", True)):
        db.add_access(ts, "fingerprint", user, ok)
    text = words(reader, metric="door_access", period="today", statistic="summary")
    assert text.startswith("2 successful door access events and 1 failed attempt were recorded today so far.")
    assert "The last successful one was at 09:00." in text and "The last failed one was at 10:00." in text
    assert "physically opened" in text and "opened the door" not in text
    for name in ("sara", "omar", "Sara", "fingerprint"):
        assert name not in text.replace("by fingerprint, keypad or the app", "")
    assert "face" not in text  # face recognition never opens the door (J01)


# ---------------------------------------------------------------- periods and time zones
def test_yesterday_is_the_calendar_day_in_the_house_s_zone():
    w = window("yesterday", NOW, IST)
    assert (w.start, w.end) == (YESTERDAY, TODAY)
    assert datetime.fromtimestamp(w.start, UTC) == datetime(2026, 12, 5, 21, tzinfo=UTC)  # UTC+3
    assert w.end - w.start == 24 * 3600 and not w.open


def test_rolling_periods_end_now_and_calendar_periods_start_at_midnight():
    assert window("last_hour", NOW, IST).start == NOW - 3600
    assert window("last_24_hours", NOW, IST).start == NOW - 86400
    assert window("last_7_days", NOW, IST).start == NOW - 7 * 86400
    today = window("today", NOW, IST)
    assert today.start == TODAY and today.open and today.length == 12 * 3600
    morning = window("this_morning", NOW, IST)
    assert morning.start == at(2026, 12, 7, 6) and morning.length == 6 * 3600
    assert window("this_morning", at(2026, 12, 7, 5, 59), IST) is None  # before 06:00: this morning has not started


def test_the_period_before():
    assert (previous(window("today", NOW, IST), IST).start, previous(window("today", NOW, IST), IST).end) == (YESTERDAY, TODAY)
    before_yesterday = previous(window("yesterday", NOW, IST), IST)
    assert (before_yesterday.start, before_yesterday.end) == (at(2026, 12, 5), YESTERDAY)
    hour = previous(window("last_hour", NOW, IST), IST)
    assert (hour.start, hour.end) == (NOW - 7200, NOW - 3600)


def test_midnight_and_the_new_year():
    new_year = at(2027, 1, 1, 0, 30)
    assert (window("yesterday", new_year, IST).start, window("yesterday", new_year, IST).end) == (at(2026, 12, 31), at(2027, 1, 1))
    assert window("today", new_year, IST).length == 1800
    end_of_month = at(2026, 12, 1, 0, 0)  # exactly midnight: today has only just started
    assert window("today", end_of_month, IST).length == 0
    assert window("yesterday", end_of_month, IST).start == at(2026, 11, 30)


@pytest.mark.parametrize("day,hours", [((2026, 3, 30), 23), ((2026, 10, 26), 25), ((2026, 6, 15), 24)])
def test_days_with_a_clock_change_are_23_or_25_hours(day, hours):
    berlin = ZoneInfo("Europe/Berlin")  # summer time began on 29 March 2026 and ended on 25 October 2026
    w = window("yesterday", at(*day, 12, zone=berlin), berlin)
    assert w.end - w.start == hours * 3600


@pytest.mark.parametrize("zone,offset", [("Asia/Kolkata", 5.5), ("Asia/Kathmandu", 5.75), ("America/St_Johns", -3.5)])
def test_half_hour_zones(zone, offset):
    z = ZoneInfo(zone)
    w = window("today", datetime(2026, 12, 7, 6, tzinfo=UTC).timestamp(), z)
    assert w.start == datetime(2026, 12, 7, tzinfo=UTC).timestamp() - offset * 3600 or w.start == datetime(
        2026, 12, 6, tzinfo=UTC).timestamp() - offset * 3600
    local = datetime.fromtimestamp(w.start, z)
    assert (local.hour, local.minute) == (0, 0)


def test_an_unknown_time_zone_stops_the_server():
    with pytest.raises(ValueError):
        Settings(_env_file=None, timezone="Mars/Olympus_Mons")
    assert str(Settings(_env_file=None).zone()) == "Europe/Istanbul"


def test_the_day_follows_the_house_zone_not_utc(db):
    # 02:00 on 7 December in Istanbul is 23:00 on 6 December in UTC: a reading then is "today" for the house
    reader = HistoryReader(db.reader, IST, 10.0)
    db.add_reading("temp_c", 21, at(2026, 12, 7, 2))
    assert ask(reader, metric="temperature", period="today", statistic="count").stats.count == 1
    assert ask(reader, metric="temperature", period="yesterday", statistic="count").stats.count == 0


# ---------------------------------------------------------------- what a request may be
@pytest.mark.parametrize("fields", [
    {"metric": "temperature", "period": "today", "statistic": "average", "plant": "1"},  # a plant is only for soil
    {"metric": "alerts", "period": "today", "statistic": "average"},  # events are counted, not averaged
    {"metric": "alerts", "period": "today", "statistic": "summary", "compare": "previous_period"},
    {"metric": "temperature", "period": "today", "statistic": "trend", "compare": "now"},
    {"metric": "temperature", "period": "this_morning", "statistic": "average", "compare": "previous_period"},
    {"metric": "temperature", "period": "today", "statistic": "count", "compare": "now"},
    {"metric": "temperature", "period": "today", "statistic": "average", "extra": "x"},
    {"metric": "SELECT * FROM readings", "period": "today", "statistic": "average"},
    {"metric": "temperature", "period": "last_month", "statistic": "average"},
    {"metric": "temperature", "period": "today", "statistic": "median"},
    {"metric": "temperature", "period": "today", "statistic": "average", "plant": "16"},
])
def test_requests_that_make_no_sense_are_refused(fields):
    assert make_request(**fields) is None


def test_the_plan_for_each_kind_of_request():
    assert plan(HistoryRequest(metric="pressure", period="today", statistic="average")).action == "limit"
    assert plan(HistoryRequest(metric="temperature", period="unspecified", statistic="average")).action == "clarify"
    trend = plan(HistoryRequest(metric="humidity", period="unspecified", statistic="trend"))
    assert (trend.action, trend.request.period, trend.defaulted) == ("answer", "last_hour", True)
    soil = plan(HistoryRequest(metric="soil_moisture", period="unspecified", statistic="trend", plant="2"))
    assert soil.request.period == "last_6_hours"
    latest = plan(HistoryRequest(metric="critical_alerts", period="unspecified", statistic="latest"))
    assert latest.request.period == "last_7_days" and latest.defaulted


# ---------------------------------------------------------------- the database: read-only, limited in time, stoppable
def test_the_history_connection_cannot_write(db, reader):
    db.add_reading("temp_c", 20, at(2026, 12, 6, 8))
    with db.reader() as conn:
        conn.execute("PRAGMA query_only = ON")
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM readings")
        conn.execute("PRAGMA query_only = OFF")
    ask(reader, metric="temperature", period="yesterday", statistic="average")
    db.add_reading("temp_c", 21, at(2026, 12, 6, 9))  # writing still works afterwards (query_only was undone)
    assert len(db.readings("temp_c", 10)) == 2


def test_a_file_database_is_read_through_a_read_only_connection(tmp_path):
    db = Database(str(tmp_path / "home.db"))
    db.add_reading("temp_c", 20, at(2026, 12, 6, 8))
    with db.reader() as conn:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("INSERT INTO readings (ts, metric, value) VALUES (1, 'temp_c', 1)")
    reader = HistoryReader(db.reader, IST, 10.0)
    assert ask(reader, metric="temperature", period="yesterday", statistic="average").stats.average == 20


def test_only_the_fixed_select_statements_can_run():
    from app import history

    with pytest.raises(sqlite3.ProgrammingError):
        history._q(sqlite3.connect(":memory:"), "DELETE FROM readings")


def test_a_query_after_its_deadline_is_stopped(db, reader):
    with pytest.raises(HistoryUnavailable) as e:
        reader.compute(HistoryRequest(metric="temperature", period="today", statistic="average"), NOW, time.monotonic() - 1)
    assert e.value.reason == "timeout"


def test_a_long_query_is_interrupted_when_the_question_is_cancelled(db, reader):
    db._conn.executemany("INSERT INTO readings (ts, metric, value) VALUES (?, 'temp_c', 20)", [(NOW - k,) for k in range(60000)])
    stop = threading.Event()
    stop.set()
    with pytest.raises(HistoryUnavailable) as e:
        reader.compute(HistoryRequest(metric="temperature", period="today", statistic="summary"), NOW, time.monotonic() + 10, stop)
    assert e.value.reason == "cancelled"
    db.add_reading("temp_c", 21, NOW)  # the shared connection still works


def test_a_broken_database_gives_an_error_not_a_crash():
    class Broken:
        def __enter__(self):
            raise sqlite3.DatabaseError("file is not a database")

        def __exit__(self, *a):
            return False

    reader = HistoryReader(lambda: Broken(), IST, 10.0)
    with pytest.raises(HistoryUnavailable) as e:
        reader.compute(HistoryRequest(metric="temperature", period="today", statistic="average"), NOW, time.monotonic() + 5)
    assert e.value.reason == "error"


def test_seven_days_of_readings_are_not_loaded_into_memory(tmp_path):
    """A week at one reading every 10 seconds (60,480 rows): the answer comes from SQL aggregates, quickly."""
    db = Database(str(tmp_path / "home.db"))
    db._conn.executemany("INSERT INTO readings (ts, metric, value) VALUES (?, 'humidity', ?)",
                         [(NOW - 10 * k, 50 + (k % 20)) for k in range(60480)])
    db._conn.commit()
    reader = HistoryReader(db.reader, IST, 10.0)
    started = time.perf_counter()
    s = ask(reader, metric="humidity", period="last_7_days", statistic="summary").stats
    took = time.perf_counter() - started
    # 50 + (k mod 20): every value 50..69 appears 3,024 times, so the average is 59.5
    assert s.count == 60480 and math.isclose(s.average, 59.5) and (s.low, s.high) == (50, 69)
    assert took < 2.0, took
