"""The rules for questions about the past (Stage 2.3.6): word patterns -> a HistoryRequest of fixed values.

jarvis.py only calls this for a sentence that is not a command and got past every guard (secrets, orders, injections),
so nothing here can lead to an action. The result is one of:

    request   one clear HistoryRequest (or two, for two readings with the same period: "requests")
    limit     the question is about something that is not saved, a period JARVIS does not support, the future, or people
    clarify   which period was meant ("what was the average temperature?"): JARVIS asks, it never invents a period
    narrow    more than two readings at once
    weak      it is about the past, but the words do not say clearly what: a model decides (rules-only mode: JARVIS
              explains what it can answer)

A trend in the present tense without a period ("is the humidity rising?") is about the recent past: the period is left
"unspecified" and history.plan() uses a documented default that the answer names. A past-tense question without a
period ("how much did the temperature change?") gets a question back instead.
"""
import re
from dataclasses import dataclass
from typing import Literal

from .history import MAX_PLANT, HistoryRequest, make_request

NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
           "eleven": 11, "twelve": 12, "first": 1, "second": 2, "third": 3, "zero": 0}
DAYS = r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|weekend)s?"
MONTHS = r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"


@dataclass(frozen=True)
class Parsed:
    kind: Literal["request", "requests", "limit", "clarify", "narrow", "weak"]
    request: HistoryRequest | None = None
    requests: tuple[HistoryRequest, ...] = ()
    reason: str | None = None  # limit: a key of jarvis_answers.HISTORY_LIMITS


# ---------------------------------------------------------------- what it is about
ALERT_WORD = re.compile(r"\b(?:alerts?|warnings?|notifications?|alarms?)\b")
ALERT_KINDS = (  # the first that matches
    ("fire_alerts", re.compile(r"\b(?:fires?|flames?|smoke|gas)\b")),
    ("critical_alerts", re.compile(r"\b(?:critical|serious|urgent)\b")),
    ("mold_alerts", re.compile(r"\b(?:mou?ld|mildew)\b")),
    ("intrusion_alerts", re.compile(r"\b(?:intru\w+|burglar\w*|unknown (?:person|people|face)|strangers?)\b")),
    ("door_alerts", re.compile(r"\b(?:door|failed|attempts?|break[- ]?in)\b")),
    ("plant_alerts", re.compile(r"\b(?:plants?|soil|dry)\b")),
)
FIRE_EVENT = re.compile(r"\b(?:was|were) there (?:a |any )?(?:fires?|flames?)\b|\b(?:last|latest|any) fires?\b")
DOOR = re.compile(r"\b(?:door|entrance|front door|lock)\b")
ACCESS = re.compile(
    r"\baccess\w*\b|\bentr(?:y|ies)\b|\bunlocks\b|\bunlock (?:events?|attempts?)\b|\bfingerprints?\b|\bkeypad\b|"
    r"\b(?:failed|successful) (?:door )?(?:attempts?|tries|entries)\b|\b(?:door|access|entry) attempts?\b|"
    r"\b(?:get|got|gets|let) (?:in|access)\b|\bhow (?:many|often)\b.*\bunlocked\b|\bunlocked\b.*\bhow (?:many|often)\b|"
    r"\b(?:number of|count of) (?:times )?\b.*\bunlocked\b"
)
LOCK_STATE = re.compile(r"\b(?:locked|unlocked|lock|opened|open|closed|shut)\b")
IDENTITY = re.compile(
    r"^who\b|\bwhich (?:person|people|user|users|finger)\b|\bwhose\b|\b(?:user ?names?|names?) (?:of|in|from)\b|\bby whom\b"
)
DEVICE_HISTORY = re.compile(
    r"\b(?:fans?|heaters?|lights?|lamps?|grow ?lights?|grow lamps?|pumps?|humidifiers?|buzzers?|sirens?|devices?)\b"
)
SECURITY_HISTORY = re.compile(r"\b(?:security|armed|disarmed|alarm system)\b")
CONNECTION_HISTORY = re.compile(r"\b(?:mqtt|broker|connected|connection|online|offline|boards?|sensors?|wi-?fi|network)\b")
UNRECORDED_READING = (
    ("pressure", re.compile(r"\b(?:pressure|barometric|barometer)\b")),
    ("gas", re.compile(r"\bgas\b")),
    ("flame", re.compile(r"\bflames?\b|\bflame sensor\b|\bfire sensor\b|\bsmoke\b")),
)
SENSOR_WORDS = (
    ("air_quality", re.compile(r"\bair quality\b|\biaq\b|\bstuffy\b|\b(?:air|it) (?:got |getting |is |was )?(?:better|worse)\b|\bair (?:been )?(?:improv\w*|worsen\w*)\b")),
    ("temperature", re.compile(
        r"\b(?:temperatures?|temp|warm|warmer|warmest|warmth|warming|hot|hotter|hottest|cold|colder|coldest|cool|cooler|"
        r"coolest|cooling|chilly|chillier|degrees|heat|toasty|toastier|freezing)\b")),
    ("humidity", re.compile(
        r"\b(?:humidity|humid|muggy|steamy|clammy|vapou?r)\b|\b(?:moisture|damp\w*|wet\w*|dry|dryer|drier|driest)\b(?=.*\bair\b)|"
        r"\bair\b.*\b(?:moisture|damp\w*|wet\w*)\b")),
    ("soil_moisture", re.compile(r"\b(?:soil|plants?|pots?|thirsty|watering)\b")),
)
WATER_WORD = re.compile(r"\b(?:moisture|moist|damp\w*|wet\w*|dry|dryer|drier|driest|drying)\b")
PLANT = re.compile(rf"\bplant (?:number |no\.? |#)?(\d+|{'|'.join(NUMBERS)})\b|\b(\d+|{'|'.join(NUMBERS)})(?:st|nd|rd|th)? plant\b")
EVERY_PLANT = re.compile(r"\b(?:which|each|every|all|both) (?:of (?:the|my) )?plants?\b|\bplants\b")

# ---------------------------------------------------------------- when
PERIODS = (  # checked in this order; the first that matches
    ("this_morning", re.compile(r"\bthis morning\b|\bsince (?:the )?morning\b")),
    ("yesterday", re.compile(r"\byesterday(?:'s)?\b")),
    ("last_hour", re.compile(r"\b(?:last|past|previous) (?:1 |one )?hour\b|\blast 60 minutes\b|\bthis hour\b|\bthe last hour\b")),
    ("last_6_hours", re.compile(r"\b(?:last|past|previous) (?:6|six) hours\b")),
    ("last_12_hours", re.compile(r"\b(?:last|past|previous) (?:12|twelve) hours\b")),
    ("last_24_hours", re.compile(r"\b(?:last|past|previous) (?:24|twenty[- ]?four) hours\b|\b24[- ]hours?\b|\b(?:last|past) day\b")),
    ("last_3_days", re.compile(r"\b(?:last|past|previous) (?:3|three) days\b")),
    ("last_7_days", re.compile(r"\b(?:last|past|previous) (?:7|seven) days\b|\bpast week\b")),
    ("today", re.compile(r"\btoday(?:'s)?\b|\bthis day\b|\bso far\b")),
)
UNSUPPORTED_PERIOD = re.compile(
    "|".join((
        r"\b(?:last|this|past|previous) (?:night|evening|afternoon|weekend|week|month|year|winter|summer|spring|autumn)\b",
        r"\b(?:week|month|year)'s\b", r"\btonight\b|\bovernight\b|\bduring the night\b|\bat night\b|\bin the night\b",
        r"\bthis (?:afternoon|evening)\b", rf"\b(?:on |last |this )?{DAYS}\b", rf"\b{MONTHS}\b",
        r"\bat (?:noon|midnight|\d)|\b\d{1,2} ?(?:am|pm|o'clock)\b|\b\d{1,2}:\d\d\b",
        r"\b(?:\d+|an?|one|two|three|four|five|six|seven|eight|nine|ten|few|couple of) (?:seconds?|minutes?|hours?|days?|weeks?|months?|years?) ago\b",
        # any other number of minutes, hours or days than the supported 6, 12 and 24 hours and 3 and 7 days
        r"\b(?:last|past|previous) (?!(?:6|six|12|twelve|24|twenty[- ]?four) hours\b)(?!(?:3|three|7|seven) days\b)"
        r"(?:\d+|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|thirty|few|couple of) "
        r"(?:minutes|hours|days|weeks|months|years)\b",
        r"\b(?:last|past|previous) (?:minute|month|year|fortnight)\b",
        r"\bin (?:19|20)\d\d\b|\b\d{1,4}[/-]\d{1,2}\b|\bday before yesterday\b",
    ))
)
FUTURE = re.compile(
    r"\b(?:will|going to|forecast\w*|predict\w*|tomorrow|tonight|next (?:hour|day|week|month|few))\b|\bgonna\b"
)
PREVIOUS = re.compile(
    r"\b(?:the )?(?:hour|6 hours|six hours|12 hours|twelve hours|24 hours|3 days|three days|7 days|seven days|days?|week) "
    r"before(?: that| it)?\b|\bprevious (?:hour|period|6 hours|12 hours|24 hours|3 days|7 days|week)\b|\bbefore that\b|"
    r"\blast week's\b|\bweek before\b"
)
NOW = re.compile(r"\b(?:now|currently|current|right now|at the moment|at present|presently)\b")

# ---------------------------------------------------------------- how
# "mean" only as the statistic ("the mean temperature", "mean over the last hour"), never "what do you mean".
MEAN = r"\bmean (?:temp\w*|humidity|air|soil|value|level|reading|moisture|over|for|of|in|during|since)\b"
STATISTICS = (  # checked in this order
    ("count", re.compile(r"\bhow many\b|\bnumber of\b|\bhow often\b|\bcount\b|\bhow many times\b")),
    ("range", re.compile(r"\b(?:range|vary|varied|varies|variation|spread|fluctuat\w*|swing)\b")),
    ("average", re.compile(rf"\b(?:average|averaged|averages|avg)\b|{MEAN}")),
    ("minimum", re.compile(r"\b(?:lowest|minimum|min|coldest|coolest|driest|least)\b")),
    ("maximum", re.compile(r"\b(?:highest|maximum|max|peak|warmest|hottest|wettest|dampest|most humid|most(?! recent))\b")),
    ("latest", re.compile(
        r"\b(?:latest|most recent|final)\b|\blast (?!(?:1 |one |\d+ |two |three |six |seven |twelve |twenty[- ]?four |few )?"
        r"(?:hours?|days?|minutes?|night|week|weekend|month|year|morning|evening|afternoon)\b)\w+|\bwhen was the last\b|\bwhen did\b")),
    ("trend", re.compile(
        r"\b(?:ris(?:e|es|ing|en)|rose|fall(?:s|ing|en)?|fell|increas\w*|decreas\w*|climb\w*|drop\w*|improv\w*|worsen\w*|"
        r"steady|stable|trends?|trending|chang(?:e|ed|es|ing)|warming|cooling|drying|dried)\b|"
        r"\b(?:go|goes|going|gone|went) (?:up|down)\b|\bgetting (?:\w+er|worse|better|more \w+|less \w+|hot|cold|warm|dry|humid|damp|wet)\b|"
        r"\b(?:get|gets|got|become|became) (?:\w+er|worse|better|more \w+|less \w+)\b|\bheating up\b")),
    ("summary", re.compile(
        r"\bhow (?:was|were|has|have)\b|\bwhat was (?:it|the \w+(?: \w+)?) like\b|\blike\b|\bsummar\w*|\bhistory\b|\boverview\b|"
        r"\bhow (?:humid|warm|hot|cold|dry|damp|wet) (?:was|has)\b|\brecorded\b")),
)
COMPARATIVE = re.compile(
    r"\b(?:warmer|hotter|colder|cooler|more humid|less humid|drier|dryer|wetter|damper|higher|lower|better|worse|more|less)\b"
    r"(?:\s+\w+){0,6}?\s+than\b|\bcompar\w*|\bversus\b|\bvs\.?\b|\b(?:today|yesterday)(?:'s)? and (?:today|yesterday)\b|"
    r"\bdifference between\b"
)
GETTING = re.compile(r"\b(?:get|gets|got|getting|become|became|grow|grew|growing) (?:\w+er|worse|better|more \w+|less \w+)\b")
COMPARATIVE_WORD = re.compile(r"\b(?:warmer|hotter|colder|cooler|drier|dryer|wetter|damper|higher|lower|better|worse)\b")
PRESENT_TREND = re.compile(
    r"^(?:is|are)\b|\b(?:is|are|been) (?:\w+ ){0,3}(?:ris|fall|increas|decreas|climb|drop|improv|worsen|chang|warm|cool|dry|"
    r"getting|going|heating|trending)\w*|\bdrying out\b"
)
PRESENT_TREND_BLOCK = re.compile(r"\b(?:did|was|were|how much)\b")
STAT_WORDS = re.compile(
    r"\b(?:average|averaged|avg|range|vary|varied|variation|spread|fluctuat\w*|lowest|highest|minimum|maximum|min|max|"
    r"peak|coldest|hottest|warmest|driest|wettest|trends?|history|historical|readings? (?:were|was) (?:recorded|saved)|"
    rf"recorded|saved|samples?)\b|\bhow many (?:\w+ )*readings?\b|\bclimb\w*|\bdrying out\b|\bsteady\b|{MEAN}"
    r"|\b(?:getting|get|gets|got|become|became) (?:more|less) \w+"
)
# "Which plant has the lowest soil moisture?" is about now: an extreme in the present tense, without a period.
CURRENT_EXTREME = re.compile(r"^(?:which|what) plants? (?:is|are|has|have|needs?)\b|^which (?:of (?:the|my) )?plants? (?:is|are|has|have)\b")


def _plant(t: str) -> str | None:
    m = PLANT.search(t)
    if not m:
        return None
    word = m.group(1) or m.group(2)
    return str(NUMBERS[word] if word in NUMBERS else int(word))


def is_history(t: str, about_another_time: bool) -> bool:
    """More than the old test (jarvis._is_about_another_time): also a statistic or an event word with a period
    ("what's the temperature range for today", "any dry plant warnings today"), and a trend word ("is humidity climbing")."""
    if about_another_time:
        return True
    period = any(p.search(t) for _, p in PERIODS) or UNSUPPORTED_PERIOD.search(t)
    if CURRENT_EXTREME.search(t) and not period:
        return False
    if STAT_WORDS.search(t):
        return True
    if period and (ALERT_WORD.search(t) or ACCESS.search(t)):
        return True
    return False


def _period(t: str) -> tuple[str | None, bool]:
    """(the period, whether a second, earlier one is also named). None if the period is not one JARVIS supports."""
    found = [name for name, pattern in PERIODS if pattern.search(t)]
    if {"today", "yesterday"} <= set(found):
        return "today", True
    if UNSUPPORTED_PERIOD.search(t):
        if "last_7_days" in found and re.search(r"\blast week's\b|\bweek before\b", t):
            return "last_7_days", True
        return None, False
    if not found:
        return "unspecified", False
    return found[0], bool(PREVIOUS.search(t))


def _statistic(t: str) -> str | None:
    for name, pattern in STATISTICS:
        if pattern.search(t):
            return name
    return None


def _sensor_metrics(t: str) -> list[str]:
    found = [name for name, pattern in SENSOR_WORDS if pattern.search(t)]
    if "soil_moisture" in found and "humidity" in found and not re.search(r"\bhumid(?:ity)?\b|\bair\b", t):
        found.remove("humidity")  # "wetter" about a plant
    if "temperature" in found and "humidity" in found and re.search(r"\bvapou?r\b", t) and not re.search(r"\btemp", t):
        found.remove("temperature")
    if WATER_WORD.search(t) and not found:
        return ["?water"]  # water without saying where: the air or the soil
    if "soil_moisture" not in found and _plant(t) is not None:
        found.append("soil_moisture")
    return found


def parse(t: str) -> Parsed:
    """t: normalised, without polite words or fillers, and past every guard (jarvis.py)."""
    # the future and people come first: they are never answered with saved data
    if FUTURE.search(t):
        return Parsed("limit", reason="future")
    if IDENTITY.search(t):
        return Parsed("limit", reason="people")
    if re.search(r"\b(?:who|anyone|anybody|someone|somebody|people)\b.*\b(?:home|here|house|inside)\b", t) and not ALERT_WORD.search(t):
        return Parsed("limit", reason="people")

    period, earlier = _period(t)
    metric = _event_metric(t)
    if metric is None:
        limit = _unrecorded(t)
        if limit:
            return Parsed("limit", reason=limit)
    if period is None:
        return Parsed("limit", reason="period")

    if metric is not None:
        return _event(t, metric, period, earlier)
    metrics = _sensor_metrics(t)
    if not metrics or metrics == ["?water"]:
        return Parsed("weak")
    if len(metrics) > 2:
        return Parsed("narrow")
    requests = []
    for m in metrics:
        r = _sensor(t, m, period, earlier)
        if r is None or r.kind != "request":
            return r if r is not None and len(metrics) == 1 else Parsed("weak")
        requests.append(r.request)
    if len(requests) == 2:
        return Parsed("requests", requests=tuple(requests))
    return Parsed("request", request=requests[0])


def _event_metric(t: str) -> str | None:
    if ALERT_WORD.search(t):
        if re.search(r"\b(?:sounding|beeping|ringing|going off|on)\b", t) and re.search(r"\b(?:alarm|siren|buzzer)\b", t) and not re.search(r"\balerts?\b|\bwarnings?\b", t):
            return None  # the siren itself: a device
        if re.search(r"\balarm system\b", t) and not re.search(r"\balerts?\b|\bwarnings?\b|\bnotifications?\b", t):
            return None
        for name, pattern in ALERT_KINDS:
            if pattern.search(ALERT_WORD.sub(" ", t)):
                return name
        return "alerts"
    if FIRE_EVENT.search(t) and not re.search(r"\bsensor\b", t):
        return "fire_alerts"
    if DOOR.search(t) and ACCESS.search(t):
        return "door_access"
    if re.search(r"\b(?:failed|successful) (?:door )?(?:attempts?|entries|tries)\b|\baccess (?:events?|attempts?)\b|"
                 r"\bunlock (?:events?|attempts?)\b|\bunlocks\b|\bfingerprints?\b|\bkeypad\b", t):
        return "door_access"  # these are always about the door
    return None


def _unrecorded(t: str) -> str | None:
    if DOOR.search(t) and LOCK_STATE.search(t):
        return "door_lock"
    if re.search(r"\b(?:opened|open)\b", t) and DOOR.search(t):
        return "door_lock"
    for name, pattern in UNRECORDED_READING:
        if pattern.search(t):
            return name
    if DEVICE_HISTORY.search(t) and not re.search(r"\b(?:plants?|soil)\b(?! ?(?:light|lamp))", DEVICE_HISTORY.sub(" ", t)):
        if not any(p.search(DEVICE_HISTORY.sub(" ", t)) for _, p in SENSOR_WORDS[:3]):
            return "devices"
    if SECURITY_HISTORY.search(t):
        return "security"
    sensors = [name for name, pattern in SENSOR_WORDS if pattern.search(t)]
    if CONNECTION_HISTORY.search(t) and not sensors and not re.search(r"\breadings?\b", t):
        return "connection"
    return None


def _event(t: str, metric: str, period: str, earlier: bool) -> Parsed:
    statistic = _statistic(t)
    if statistic in ("latest",) or re.search(r"\bwhen\b", t):
        statistic = "latest"
    elif statistic == "count":
        pass
    elif statistic in (None, "summary", "trend") or re.search(r"\b(?:any|were there|was there|did we get|did we have)\b", t):
        statistic = "summary"
    else:
        return Parsed("weak")
    compare = "previous_period" if (earlier or COMPARATIVE.search(t)) and statistic == "count" else "none"
    if earlier and statistic != "count":
        statistic, compare = "count", "previous_period"
    if COMPARATIVE.search(t) and re.search(r"\bmore\b|\bfewer\b|\bless\b", t) and period == "today":
        statistic, compare = "count", "previous_period"
    request = make_request(metric=metric, period=period, statistic=statistic, compare=compare)
    if request is None:
        return Parsed("weak")
    if period == "unspecified" and not (statistic == "latest" and compare == "none"):
        return Parsed("clarify", request=request)
    return Parsed("request", request=request)


def _sensor(t: str, metric: str, period: str, earlier: bool) -> Parsed | None:
    statistic = _statistic(t)
    plant = "all"
    if metric == "soil_moisture":
        found = _plant(t)
        if found is not None:
            if int(found) > MAX_PLANT:
                return Parsed("limit", reason="plant_range")
            plant = found
    compare = "none"
    # "was the soil wetter yesterday?": a comparative word with one calendar day compares that day with the other one
    comparative = COMPARATIVE.search(t) or ((earlier or period in ("today", "yesterday")) and COMPARATIVE_WORD.search(t))
    if comparative and not re.search(r"\bthan\b|\bcompar|\bversus\b|\bvs\b", t) and GETTING.search(t):
        comparative = None  # "did it get worse yesterday?": a change during that day, not one day against the other
    if NOW.search(t) and period != "unspecified":
        compare = "now"
        if statistic in (None, "summary", "trend", "count", "range"):
            statistic = "average"
    elif earlier or (comparative and period in ("today", "yesterday") and re.search(r"\btoday\b|\byesterday\b", t)):
        compare = "previous_period"
        if period == "yesterday" and not earlier:
            period = "today"  # "was the soil wetter yesterday?": yesterday compared with today
        if statistic in (None, "summary", "trend", "latest"):
            statistic = "average"
    elif comparative and period != "unspecified" and re.search(r"\bthan\b", t) and PREVIOUS.search(t):
        compare = "previous_period"
        statistic = statistic if statistic in ("average", "minimum", "maximum", "range", "count") else "average"
    elif comparative and period == "unspecified":
        return Parsed("clarify", request=make_request(metric=metric, period="unspecified", statistic="average", plant=plant))
    if statistic is None:
        statistic = "summary"
    if statistic == "trend" and compare != "none":
        statistic = "average"
    request = make_request(metric=metric, period=period, statistic=statistic, plant=plant, compare=compare)
    if request is None:
        return None
    if period == "unspecified":
        if statistic == "trend" and PRESENT_TREND.search(t) and not PRESENT_TREND_BLOCK.search(t):
            return Parsed("request", request=request)  # history.plan() uses the documented recent default
        if statistic == "latest" and compare == "none":
            return Parsed("request", request=request)
        return Parsed("clarify", request=request)
    return Parsed("request", request=request)


def with_said_period(request: HistoryRequest, question: str) -> HistoryRequest:
    """A model's history request, with a period only if the question names it (Stage 2.3.6). A small model can invent one
    ("was anything burning earlier" -> the last 3 days); then the period becomes "unspecified", so JARVIS asks which period
    (or uses the documented default for a trend or the latest value) instead of answering for a period nobody said."""
    if request.period == "unspecified":
        return request
    t = " ".join(question.lower().split())
    said = {name for name, pattern in PERIODS if pattern.search(t)}
    if request.compare != "none" and said & {"today", "yesterday"}:
        said |= {"today", "yesterday"}  # "was the soil wetter yesterday?" compares today with yesterday
    if request.period in said:
        return request
    return make_request(**{**request.fields(), "period": "unspecified"}) or request


# ---------------------------------------------------------------- whole questions, for suggestions
_PP = {"today": "today", "yesterday": "yesterday", "last_24_hours": "in the last 24 hours", "last_hour": "in the last hour"}
_NAMES = {"temperature": "temperature", "humidity": "humidity", "air_quality": "air quality", "soil_moisture": "soil moisture"}
_EVENTS = {"alerts": "alerts", "fire_alerts": "fire alerts", "critical_alerts": "critical alerts", "mold_alerts": "mold warnings",
           "plant_alerts": "dry plant warnings", "intrusion_alerts": "intruder alerts", "door_alerts": "failed door attempts alerts"}


def question_for(request: HistoryRequest, period: str) -> str:
    """A whole question that the rules understand as this request with this period (a test checks every one)."""
    pp = _PP[period]
    if request.metric == "door_access":
        return f"How many door access events were there {pp}?"
    if request.metric in _EVENTS:
        many = _EVENTS[request.metric]
        return f"How many {many} were recorded {pp}?" if request.statistic == "count" else f"Were there any {many} {pp}?"
    name = _NAMES[request.metric]
    if request.metric == "soil_moisture":
        name = f"soil moisture of plant {request.plant}" if request.plant != "all" else "soil moisture of each plant"
    return {
        "average": f"What was the average {name} {pp}?",
        "minimum": f"What was the lowest {name} {pp}?",
        "maximum": f"What was the highest {name} {pp}?",
        "range": f"How much did the {name} vary {pp}?",
        "latest": f"What was the last {name} recorded {pp}?",
        "count": f"How many {name} readings were saved {pp}?",
        "trend": f"Has the {name} changed {pp}?",
        "summary": f"How was the {name} {pp}?",
    }[request.statistic]


def suggestions(request: HistoryRequest) -> list[str]:
    plain = request.model_copy(update={"compare": "none"}) if request.compare != "none" else request
    if plain.metric in _NAMES and plain.statistic == "count" and request.compare != "none":
        plain = plain.model_copy(update={"statistic": "average"})
    return [question_for(plain, "today"), question_for(plain, "last_24_hours")]
