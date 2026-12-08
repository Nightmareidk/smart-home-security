"""JARVIS's read-only history (Stage 2.3.6, docs/JARVIS_HISTORY.md): what was SAVED over a period, worked out here.

    question -> the rules (history_rules.py) or a language model choose a HistoryRequest: fixed values only, never SQL
             -> HistoryRequest checks the combination
             -> plan() decides: answer it, ask which period, or explain that it is not saved
             -> HistoryReader reads the database with fixed, parameterised queries on a read-only connection, in a worker
                thread, with a time limit, and works out every number in Python or SQLite
             -> jarvis_answers.py writes the words

Nothing here can change the database: the connection is read-only (and "query_only" on top), and only the SELECT
statements below are ever run. A model never sees a reading, and its words are never shown.

What is saved (hub.py): temperature (temp_c), humidity and air quality (iaq) of the bathroom, and the soil moisture of
each plant (soil_<n>), each at most once every reading_store_interval seconds (10 by default), only from live, valid
readings. Alerts (when each was raised, its kind and severity, and whether it is acknowledged NOW), and door access
events (each check at the door, or an unlock from the app, and whether it succeeded). NOT saved: air pressure, gas
levels, flame readings, the door lock, device states, security changes, who was home. Those get an honest "not saved".

Times are saved in UTC (seconds since 1970). "today", "yesterday" and "this morning" are calendar times in the house's
time zone (HOME_TIMEZONE). The other periods are rolling: the last N hours before the question.
"""
import asyncio
import math
import sqlite3
import threading
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, model_validator

# ---------------------------------------------------------------- what can be asked
# The saved sensor readings: the name in the database, and the lowest and highest value the sensor can have (state.py).
SENSOR_METRICS: dict[str, tuple[str, float, float]] = {
    "temperature": ("temp_c", -40.0, 85.0),
    "humidity": ("humidity", 0.0, 100.0),
    "air_quality": ("iaq", 0.0, 100.0),
    "soil_moisture": ("soil", 0.0, 100.0),  # one series per plant: soil_<plant>
}
# The saved alerts: a fixed condition for each kind. Only these fixed texts ever become part of a query.
ALERT_METRICS: dict[str, str] = {
    "alerts": "1 = 1",
    "fire_alerts": "type = 'fire'",
    "critical_alerts": "severity = 'critical'",
    "mold_alerts": "type = 'mold_risk' AND severity <> 'info'",  # "info" is the message that the levels are safe again
    "plant_alerts": "type = 'plant_dry'",
    "intrusion_alerts": "type IN ('intrusion', 'unknown_person')",
    "door_alerts": "type = 'door_failed_attempts'",
}
EVENT_METRICS = (*ALERT_METRICS, "door_access")
UNRECORDED = ("pressure", "gas", "flame", "door_lock", "devices")  # can be asked about, but nothing is saved
METRICS = (*SENSOR_METRICS, *EVENT_METRICS, *UNRECORDED)
PERIODS = (
    "last_hour", "last_6_hours", "last_12_hours", "last_24_hours", "today", "yesterday", "last_3_days", "last_7_days",
    "this_morning", "unspecified",
)
STATISTICS = ("average", "minimum", "maximum", "range", "latest", "count", "trend", "summary")
COMPARES = ("none", "previous_period", "now")
MAX_PLANT = 15  # plant numbers 0 to 15 can be asked about (the boards send at most 16 plants, state.py)
PLANTS = ("all", *(str(n) for n in range(MAX_PLANT + 1)))

ROLLING_HOURS = {"last_hour": 1, "last_6_hours": 6, "last_12_hours": 12, "last_24_hours": 24, "last_3_days": 72, "last_7_days": 168}
MORNING_HOUR = 6  # "this morning" and "since this morning" start at 06:00 in the house's time zone
# A trend asked about without a period ("is the humidity rising?") is about the recent past: the answer names this period.
DEFAULT_TREND_PERIOD = {"soil_moisture": "last_6_hours"}  # the soil changes slowly; everything else: the last hour
DEFAULT_LATEST_PERIOD = "last_7_days"  # "when was the last alert?"
COMPARE_NOW = ("average", "minimum", "maximum", "latest")
COMPARE_PREVIOUS = ("average", "minimum", "maximum", "range", "count", "summary")
EVENT_STATISTICS = ("count", "latest", "summary")

# Trends (docs/JARVIS_HISTORY.md): a straight line through the saved readings, using their real times.
TREND_MIN_SAMPLES = 6
TREND_MIN_COVERAGE = 0.5  # the readings must cover at least half of the period
TREND_EDGE = 0.25  # and there must be readings in its first and its last quarter
# A change smaller than this over the period is "about stable". These only describe the readings: they are not alarm or
# plant limits, and they are not used for anything else.
TREND_TOLERANCE = {"temperature": 0.5, "humidity": 3.0, "air_quality": 5.0, "soil_moisture": 3.0}
GAP_MIN_SECONDS = 300.0  # the coverage slot: 5 minutes, or 3 times the saving interval if that is longer (Coverage)
QUERY_SECONDS = 2.0  # the most time the database may take for one question
MAX_PLANTS_LISTED = 16


class HistoryRequest(BaseModel):
    """One question about the past, as fixed values. A model or the rules fill it in; nothing here is free text."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    metric: Literal[METRICS]  # type: ignore[valid-type]
    period: Literal[PERIODS]  # type: ignore[valid-type]
    statistic: Literal[STATISTICS]  # type: ignore[valid-type]
    plant: Literal[PLANTS] = "all"  # type: ignore[valid-type]
    compare: Literal[COMPARES] = "none"  # type: ignore[valid-type]

    @model_validator(mode="after")
    def _a_combination_that_makes_sense(self):
        if self.plant != "all" and self.metric != "soil_moisture":
            raise ValueError("only soil moisture has a plant")
        if self.metric in EVENT_METRICS:
            if self.statistic not in EVENT_STATISTICS:
                raise ValueError("events can only be counted, summarised or the latest one found")
            if self.compare == "now" or (self.compare == "previous_period" and self.statistic != "count"):
                raise ValueError("events can only be compared by their count with the period before")
        elif self.metric in SENSOR_METRICS:
            if self.statistic == "trend" and self.compare != "none":
                raise ValueError("a trend is not compared")
            if self.compare == "now" and self.statistic not in COMPARE_NOW:
                raise ValueError("the reading now can only be compared with an average, lowest, highest or last value")
            if self.compare == "previous_period" and self.statistic not in COMPARE_PREVIOUS:
                raise ValueError("this cannot be compared with the period before")
        if self.compare == "previous_period" and self.period == "this_morning":
            raise ValueError("this morning has no period before it")
        return self

    def fields(self) -> dict:
        return {"metric": self.metric, "period": self.period, "statistic": self.statistic, "plant": self.plant, "compare": self.compare}


def make_request(**values) -> HistoryRequest | None:
    """A request, or None if the values are not one allowed combination."""
    try:
        return HistoryRequest.model_validate(values)
    except ValueError:
        return None


@dataclass(frozen=True)
class Plan:
    """What to do with a request: answer it, ask which period, or say that it is not saved."""

    action: Literal["answer", "clarify", "limit"]
    request: HistoryRequest
    reason: str | None = None  # limit: why (a metric that is not saved, or "morning_not_started")
    defaulted: bool = False  # the period was not said, and a documented default is used (the answer names it)


def plan(request: HistoryRequest) -> Plan:
    """The same for the rules and for both models, so the same request always gets the same kind of answer."""
    if request.metric in UNRECORDED:
        return Plan("limit", request, reason=request.metric)
    if request.period != "unspecified":
        return Plan("answer", request)
    if request.statistic == "trend":
        period = DEFAULT_TREND_PERIOD.get(request.metric, "last_hour")
        return Plan("answer", request.model_copy(update={"period": period}), defaulted=True)
    if request.statistic == "latest" and request.compare == "none":
        return Plan("answer", request.model_copy(update={"period": DEFAULT_LATEST_PERIOD}), defaulted=True)
    return Plan("clarify", request)


# ---------------------------------------------------------------- periods
@dataclass(frozen=True)
class Window:
    """[start, end) in UTC seconds. open: it ends at the question's time (the rest has not happened yet)."""

    period: str
    start: float
    end: float
    open: bool
    calendar: bool
    now: float

    @property
    def length(self) -> float:
        """How much of it has happened: up to the question's time for an open period."""
        return max((self.now if self.open else self.end) - self.start, 0.0)


def _midnight(day, zone: ZoneInfo) -> float:
    """The first moment of a calendar day in the zone. On a day whose midnight is skipped by a clock change, Python's
    zoneinfo gives the moment the day really starts (fold=0 uses the offset from before the change)."""
    return datetime(day.year, day.month, day.day, tzinfo=zone).timestamp()


def window(period: str, now: float, zone: ZoneInfo) -> Window | None:
    """The period for a question asked at `now`. None for "this morning" before 06:00. One `now` for the whole question."""
    after_now = math.nextafter(now, math.inf)  # so a reading saved at exactly `now` is included
    if period in ROLLING_HOURS:
        return Window(period, now - ROLLING_HOURS[period] * 3600.0, after_now, True, False, now)
    today = datetime.fromtimestamp(now, zone).date()
    if period == "today":
        return Window(period, _midnight(today, zone), after_now, True, True, now)
    if period == "yesterday":
        return Window(period, _midnight(today - timedelta(days=1), zone), _midnight(today, zone), False, True, now)
    if period == "this_morning":
        start = datetime(today.year, today.month, today.day, MORNING_HOUR, tzinfo=zone).timestamp()
        return None if start > now else Window(period, start, after_now, True, True, now)
    raise ValueError(f"No window for {period}")


def previous(w: Window, zone: ZoneInfo) -> Window:
    """The period just before: yesterday for today (the whole day), the day before for yesterday, and for a rolling
    period the same length before it. The earlier one is always complete."""
    if w.period in ("today", "yesterday"):
        day = datetime.fromtimestamp(w.start, zone).date()
        return Window("previous_day", _midnight(day - timedelta(days=1), zone), w.start, False, True, w.now)
    length = ROLLING_HOURS[w.period] * 3600.0
    return Window(f"previous_{w.period}", w.start - length, w.start, False, False, w.now)


# ---------------------------------------------------------------- the results
@dataclass
class Coverage:
    """How much of the period has saved readings (docs/JARVIS_HISTORY.md, "Coverage and gaps").

    The period is cut into slots of `slot_seconds` from its start (5 minutes, or 3 times the saving interval if that is
    longer); the last slot can be shorter. A slot with at least one saved, valid reading is covered. A gap is a run of
    slots with none. fraction = (length - the time in empty slots) / length. So a pause shorter than one slot is never a
    gap, and a pause of two slots or more always is.
    """

    length: float
    slot_seconds: float
    slots: int = 0
    covered_slots: int = 0
    gaps: int = 0
    gap_total: float = 0.0
    longest_gap: float = 0.0
    missing_start: bool = False
    missing_end: bool = False

    @property
    def fraction(self) -> float:
        return 0.0 if self.length <= 0 else max(0.0, min(1.0, (self.length - self.gap_total) / self.length))


@dataclass
class SensorStats:
    """The saved, valid readings of one series in one period. Every number comes from the database rows."""

    window: Window
    count: int = 0
    total: float = 0.0
    low: float | None = None
    high: float | None = None
    first_ts: float | None = None
    last_ts: float | None = None
    latest: tuple[float, float] | None = None  # (ts, value)
    low_times: tuple[int, float, float] | None = None  # how often the lowest value was saved, first and last time
    high_times: tuple[int, float, float] | None = None
    invalid: int = 0  # saved values outside what the sensor can measure: never used
    coverage: Coverage | None = None
    trend: "Trend | None" = None

    @property
    def average(self) -> float | None:
        """The arithmetic average of the saved readings (each reading counts once), not weighted by time."""
        return None if self.count == 0 else self.total / self.count


@dataclass
class Trend:
    verdict: Literal["increasing", "decreasing", "stable", "insufficient"]
    change: float | None = None  # the fitted change from the first to the last reading
    start_value: float | None = None
    end_value: float | None = None
    why: str | None = None  # for "insufficient": too_few, not_spread, low_coverage


@dataclass
class EventStats:
    window: Window
    count: int = 0
    critical: int = 0
    still_open: int = 0
    successful: int = 0  # door access only
    failed: int = 0
    latest: dict | None = None
    types: list[tuple[str, int]] = field(default_factory=list)


@dataclass
class HistoryResult:
    """Everything the answer needs. Never sent to a model."""

    request: HistoryRequest
    window: Window
    defaulted: bool = False
    stats: SensorStats | EventStats | None = None
    earlier: SensorStats | EventStats | None = None  # compare previous_period
    plants: list[tuple[int, SensorStats]] | None = None  # soil moisture of every plant
    earlier_plants: dict[int, SensorStats] | None = None
    plant_known: bool = True  # a plant that has never been saved at all
    store_interval: float = 10.0


class HistoryUnavailable(Exception):
    """The database could not be read in time, or at all. reason: timeout, cancelled or error."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# ---------------------------------------------------------------- the queries (fixed text, values as parameters)
VALID = "metric = :m AND ts >= :start AND ts < :end AND value >= :low AND value <= :high"
# One pass over the period, grouped into coverage slots (at most 2,016 for 7 days): count, sum, lowest, highest, first and
# last time, and the sums for the straight line (x = hours since the start of the period, so the sums stay small).
SQL_SLOTS = f"""
SELECT CAST((ts - :start) / :slot AS INTEGER) AS k, COUNT(*), SUM(value), MIN(value), MAX(value), MIN(ts), MAX(ts),
       SUM(x), SUM(x * x), SUM(x * value),
       SUM(CASE WHEN x <= :q1 THEN 1 ELSE 0 END), SUM(CASE WHEN x >= :q3 THEN 1 ELSE 0 END)
FROM (SELECT ts, value, (ts - :start) / 3600.0 AS x FROM readings WHERE {VALID})
GROUP BY k ORDER BY k LIMIT 5000"""
# Every saved row in the period, valid or not (from the index alone). Minus the valid ones: values that cannot be right.
SQL_TOTAL = "SELECT COUNT(*) FROM readings WHERE metric = :m AND ts >= :start AND ts < :end"
SQL_LATEST = f"SELECT ts, value FROM readings WHERE {VALID} ORDER BY ts DESC, id DESC LIMIT 1"
SQL_TIMES_OF = f"SELECT COUNT(*), MIN(ts), MAX(ts) FROM readings WHERE {VALID} AND value = :v"
SQL_ANY = "SELECT 1 FROM readings WHERE metric = :m LIMIT 1"
# Every soil series, by jumping through the index (as db.SOIL_METRICS), then only those with readings in the period.
SQL_SOIL = """
WITH RECURSIVE soil(metric) AS (
    SELECT MIN(metric) FROM readings WHERE metric >= 'soil_' AND metric < 'soil`'
    UNION ALL
    SELECT (SELECT MIN(metric) FROM readings WHERE metric > soil.metric AND metric < 'soil`')
    FROM soil WHERE soil.metric IS NOT NULL
)
SELECT metric FROM soil WHERE metric IS NOT NULL LIMIT 200"""
SQL_ALERTS = """
SELECT COUNT(*), COALESCE(SUM(severity = 'critical'), 0), COALESCE(SUM(acknowledged = 0), 0)
FROM alerts WHERE ts >= :start AND ts < :end AND ({where})"""
SQL_ALERT_TYPES = """
SELECT type, COUNT(*) AS n FROM alerts WHERE ts >= :start AND ts < :end AND ({where})
GROUP BY type ORDER BY n DESC, type LIMIT 20"""
SQL_ALERT_LATEST = """
SELECT ts, type, severity, message, acknowledged FROM alerts WHERE ts >= :start AND ts < :end AND ({where})
ORDER BY ts DESC, id DESC LIMIT 1"""
# Door access: only when and whether it succeeded. Never who, never which finger or face.
SQL_ACCESS = """
SELECT COUNT(*), COALESCE(SUM(success = 1), 0), COALESCE(SUM(success = 0), 0),
       MAX(CASE WHEN success = 1 THEN ts END), MAX(CASE WHEN success = 0 THEN ts END)
FROM access_log WHERE ts >= :start AND ts < :end"""

READ_ONLY_PREFIXES = ("SELECT", "WITH")


class HistoryReader:
    """Reads the saved history for JARVIS. It is given only a way to open a read-only connection: no Hub, no commands.

    reader: Database.reader (a context manager that gives a connection). For a database file that is a new read-only
    connection that sees one moment of the data; for an in-memory database (tests) the shared one, with its lock held.
    """

    def __init__(self, reader: Callable[[], AbstractContextManager[sqlite3.Connection]], zone: ZoneInfo, store_interval: float):
        self._reader = reader
        self.zone = zone
        self.store_interval = store_interval
        self.gap_seconds = max(GAP_MIN_SECONDS, 3 * store_interval)

    # ---- the way in: a worker thread with a time limit
    async def run(self, request: HistoryRequest, now: float, seconds: float = QUERY_SECONDS, defaulted: bool = False) -> HistoryResult:
        """Works it out in a worker thread, so the server keeps handling the house (and alerts) meanwhile. After
        `seconds`, or if the question is cancelled, the query is stopped. Raises HistoryUnavailable."""
        stop = threading.Event()
        deadline = time.monotonic() + max(seconds, 0.0)
        task = asyncio.ensure_future(asyncio.to_thread(self.compute, request, now, deadline, stop, defaulted))
        task.add_done_callback(lambda t: t.cancelled() or t.exception())  # a stopped query's error is expected, not lost
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            stop.set()  # the database work stops at its next check
            raise

    def compute(self, request: HistoryRequest, now: float, deadline: float, stop: threading.Event | None = None,
                defaulted: bool = False) -> HistoryResult:
        stop = stop or threading.Event()
        if time.monotonic() >= deadline:
            raise HistoryUnavailable("timeout")
        w = window(request.period, now, self.zone)
        if w is None:
            raise ValueError("this morning has not started")  # plan_for() catches this before
        try:
            with self._reader() as conn:
                with _guarded(conn, deadline, stop):
                    return self._compute(conn, request, w, defaulted)
        except HistoryUnavailable:
            raise
        except sqlite3.OperationalError as e:
            if "interrupt" in str(e).lower():
                raise HistoryUnavailable("cancelled" if stop.is_set() else "timeout") from None
            raise HistoryUnavailable("error") from None
        except sqlite3.Error:
            raise HistoryUnavailable("error") from None

    # ---- the calculations
    def _compute(self, conn: sqlite3.Connection, request: HistoryRequest, w: Window, defaulted: bool) -> HistoryResult:
        result = HistoryResult(request, w, defaulted=defaulted, store_interval=self.store_interval)
        earlier = previous(w, self.zone) if request.compare == "previous_period" else None
        if request.metric in ALERT_METRICS:
            result.stats = _alerts(conn, ALERT_METRICS[request.metric], w)
            result.earlier = _alerts(conn, ALERT_METRICS[request.metric], earlier) if earlier else None
        elif request.metric == "door_access":
            result.stats = _access(conn, w)
            result.earlier = _access(conn, earlier) if earlier else None
        elif request.metric == "soil_moisture" and request.plant == "all":
            plants = sorted(int(m[5:]) for (m,) in _q(conn, SQL_SOIL) if m[5:].isdigit() and int(m[5:]) <= 99)
            result.plants = []
            result.earlier_plants = {} if earlier else None
            for plant in plants:
                stats = self._series(conn, request, f"soil_{plant}", w)
                if stats.count or stats.invalid:
                    result.plants.append((plant, stats))
                if earlier is not None:
                    before = self._series(conn, request, f"soil_{plant}", earlier)
                    if before.count:
                        result.earlier_plants[plant] = before
                if len(result.plants) >= MAX_PLANTS_LISTED:
                    break
        else:
            name = f"soil_{request.plant}" if request.metric == "soil_moisture" else SENSOR_METRICS[request.metric][0]
            result.stats = self._series(conn, request, name, w)
            result.earlier = self._series(conn, request, name, earlier) if earlier else None
            if request.metric == "soil_moisture" and not result.stats.count and not _q(conn, SQL_ANY, {"m": name}):
                result.plant_known = False
        return result

    def _series(self, conn: sqlite3.Connection, request: HistoryRequest, name: str, w: Window) -> SensorStats:
        _, low, high = SENSOR_METRICS[request.metric]
        hours = w.length / 3600.0
        p = {"m": name, "start": w.start, "end": w.end, "low": low, "high": high, "slot": self.gap_seconds,
             "q1": hours * TREND_EDGE, "q3": hours * (1 - TREND_EDGE)}
        s = SensorStats(w)
        slots = _q(conn, SQL_SLOTS, p)
        s.count = sum(r[1] for r in slots)
        s.invalid = _q(conn, SQL_TOTAL, p)[0][0] - s.count
        s.coverage = _coverage(w, {r[0] for r in slots}, self.gap_seconds)
        if not s.count:
            return s
        s.total = sum(r[2] for r in slots)
        s.low, s.high = min(r[3] for r in slots), max(r[4] for r in slots)
        s.first_ts, s.last_ts = min(r[5] for r in slots), max(r[6] for r in slots)
        s.latest = tuple(_q(conn, SQL_LATEST, p)[0])
        every_plant = request.metric == "soil_moisture" and request.plant == "all"  # only the values are said then
        if request.statistic in ("minimum", "maximum") and request.compare == "none" and not every_plant:  # when, how often
            s.low_times = tuple(_q(conn, SQL_TIMES_OF, {**p, "v": s.low})[0])
            s.high_times = tuple(_q(conn, SQL_TIMES_OF, {**p, "v": s.high})[0])
        if request.statistic in ("trend", "summary"):
            sums = tuple(sum(r[i] for r in slots) for i in range(7, 12))
            s.trend = _trend(sums, w, s, TREND_TOLERANCE[request.metric])
        return s


def _q(conn: sqlite3.Connection, sql: str, params: dict | None = None) -> list[tuple]:
    if not sql.lstrip().upper().startswith(READ_ONLY_PREFIXES):  # only the fixed SELECT statements above
        raise sqlite3.ProgrammingError("only reading is allowed")
    return [tuple(row) for row in conn.execute(sql, params or {}).fetchall()]


class _guarded(AbstractContextManager):
    """No writing (query_only), and a check every few thousand steps that stops the query after the deadline or when the
    question was cancelled. Both are undone afterwards, because the in-memory test database shares its connection."""

    def __init__(self, conn: sqlite3.Connection, deadline: float, stop: threading.Event):
        self.conn, self.deadline, self.stop = conn, deadline, stop

    def __enter__(self):
        self.conn.execute("PRAGMA query_only = ON")
        self.conn.set_progress_handler(lambda: int(self.stop.is_set() or time.monotonic() > self.deadline), 2000)
        return self

    def __exit__(self, *exc):
        self.conn.set_progress_handler(None, 0)
        try:
            self.conn.execute("PRAGMA query_only = OFF")
        except sqlite3.Error:
            pass
        return False


def _coverage(w: Window, covered: set[int], slot: float) -> Coverage:
    c = Coverage(w.length, slot)
    if w.length <= 0:
        return c
    c.slots = math.ceil(w.length / slot)
    covered = {min(k, c.slots - 1) for k in covered if k >= 0}  # a reading at exactly the end is in the last slot
    c.covered_slots = len(covered)
    run = 0.0
    for k in range(c.slots):
        size = min(slot, w.length - k * slot)
        if k in covered:
            if run:
                c.gaps, c.gap_total, c.longest_gap = c.gaps + 1, c.gap_total + run, max(c.longest_gap, run)
            run = 0.0
        else:
            run += size
    if run:
        c.gaps, c.gap_total, c.longest_gap = c.gaps + 1, c.gap_total + run, max(c.longest_gap, run)
    c.missing_start, c.missing_end = 0 not in covered, (c.slots - 1) not in covered
    return c


def _trend(sums: tuple, w: Window, s: SensorStats, tolerance: float) -> Trend:
    """Least squares through (time, value) of every saved reading, with the real times, so uneven spacing is fine.
    It is only given when there are enough readings, spread over the period, covering at least half of it."""
    sx, sxx, sxv, early, late = sums
    n, sv = s.count, s.total
    if n < TREND_MIN_SAMPLES:
        return Trend("insufficient", why="too_few")
    if not early or not late:
        return Trend("insufficient", why="not_spread")
    if s.coverage is None or s.coverage.fraction < TREND_MIN_COVERAGE:
        return Trend("insufficient", why="low_coverage")
    spread = n * sxx - sx * sx
    if spread <= 1e-9 * max(1.0, n * sxx):  # every reading at (nearly) the same time
        return Trend("insufficient", why="not_spread")
    slope = (n * sxv - sx * sv) / spread  # per hour
    intercept = (sv - slope * sx) / n
    x0, x1 = (s.first_ts - w.start) / 3600.0, (s.last_ts - w.start) / 3600.0
    start, end = intercept + slope * x0, intercept + slope * x1
    change = end - start
    verdict = "stable" if abs(change) < tolerance else "increasing" if change > 0 else "decreasing"
    return Trend(verdict, change=change, start_value=start, end_value=end)


def _alerts(conn, where: str, w: Window) -> EventStats:
    p = {"start": w.start, "end": w.end}
    e = EventStats(w)
    e.count, e.critical, e.still_open = _q(conn, SQL_ALERTS.format(where=where), p)[0]
    if e.count:
        e.types = [(t, n) for t, n in _q(conn, SQL_ALERT_TYPES.format(where=where), p)]
        ts, kind, severity, message, acknowledged = _q(conn, SQL_ALERT_LATEST.format(where=where), p)[0]
        e.latest = {"ts": ts, "type": kind, "severity": severity, "message": message, "acknowledged": bool(acknowledged)}
    return e


def _access(conn, w: Window) -> EventStats:
    e = EventStats(w)
    e.count, e.successful, e.failed, last_ok, last_failed = _q(conn, SQL_ACCESS, {"start": w.start, "end": w.end})[0]
    if e.count:
        e.latest = {"success_ts": last_ok, "failed_ts": last_failed}
    return e
