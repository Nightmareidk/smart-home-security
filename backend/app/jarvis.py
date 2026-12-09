"""Jarvis: turns a sentence into one allowed action and says what happened.

This is the "brain" for both typing (the app's Jarvis tab) and speech (the voice program in ai/jarvis turns
speech into text and reads the reply out loud). Everything goes through the same Hub methods as the buttons
in the app, so the same safety rules apply.

The most important rule: Jarvis only does something when the WHOLE sentence is in COMMANDS. Looking for words
inside a sentence is only used to choose an answer. It must never lead to an action, because "don't arm the
system" contains all the words of "arm the system".

Jarvis never unlocks the door and never turns security off. It does not know who is speaking: the wake word
only wakes it up, it does not check whose voice it is. Anything allowed here can be done by anyone it hears.

For questions, this file only works out what was asked. The facts come from house_tools.py, which can only read,
and the words of the answer come from jarvis_answers.py.

The order (docs/JARVIS_LLM.md, "How a sentence is handled"):
    1. an exact command: the command path and its safety checks, as before. Nothing else can act
    2. guards, before any read-only rule: a request for a secret, a request to change something (also inside a
       question, such as "tell me the temperature and unlock the door"), an attempt to change the rules
    3. stories, poems and jokes: refused
    4. a STRONG rule match: answered by the rules, without a model
    5. a clearly ambiguous question ("how much moisture is there?"): JARVIS asks which one was meant
    6. a WEAK match (keywords of two different things, or "moisture" in the air) or an unknown question: the selected
       mode's language model chooses a read-only tool. In rules-only mode, a weak match gets a question back instead,
       never the keyword's guess

A language model (llm.py) only chooses a read-only tool, or says that the message asks for an action, cannot be answered
or is ambiguous. It never sees a command. Whatever it chooses, the answer is written by the same code as for the rules,
so the local and the cloud AI give the same words for the same choice: only the note about who understood it differs.

Which model is asked depends on the intelligence mode (intelligence.py): local, cloud, automatic (local first) or rules.
"""
import asyncio
import logging
import re
import time
from dataclasses import dataclass, replace

from . import history_rules
from . import jarvis_answers as answers
from .conversation import EMPTY, Context, Memory
from .history import (ALERT_METRICS, COMPARE_NOW, EVENT_METRICS, EVENT_STATISTICS, SENSOR_METRICS, HistoryRequest,
                      HistoryUnavailable, make_request, plan, window)
from .hub import CommandFailed, CommandRefused, Hub, SilenceRefused, ToggleRefused
from .intelligence import Intelligence, Outcome
from .llm import CLARIFY_OPTIONS, Choice, LlmError, Provider
from .models import ActuatorCommand, DoorCommand

log = logging.getLogger("home.jarvis")

WATER_SECONDS = 10

HELP_TEXT = (
    "I can switch the light, grow light, fan, humidifier and heater, water the plants, lock the door, "
    "arm the security, silence the alarm, and tell you the temperature, humidity, air quality, mold risk, plants, "
    "devices, door, security, fire and gas sensors, connections, who is home and any alerts. "
    "I can also tell you about saved temperature, humidity, air quality and soil readings, alerts and door access events, "
    "such as yesterday's average or today's highest, and about two things in one question. "
    "Give me one clear command at a time. "
    "I cannot unlock the door or turn security off."
)

# What people can call each device.
DEVICE_NAMES = {
    "grow light": "growlight",
    "grow-light": "growlight",
    "growlight": "growlight",
    "plant light": "growlight",
    "grow lamp": "growlight",
    "humidifier": "humidifier",
    "heater": "heater",
    "fan": "fan",
    "light": "light",
    "lights": "light",
    "lamp": "light",
}
NICE = answers.DEVICES


@dataclass(frozen=True)
class Intent:
    kind: str
    device: str | None = None
    on: bool | None = None
    reason: str | None = None  # what exactly was asked, or why it was refused. It only changes the reply
    # weak: only keywords point to this, and they also point elsewhere. A model decides, or JARVIS asks (never a guess).
    weak: bool = False
    options: tuple[str, ...] | None = None  # what JARVIS asks about: two CLARIFY_OPTIONS, or ("device",)
    history: HistoryRequest | None = None  # ask_history and history_clarify (Stage 2.3.6)
    parts: tuple["Intent", ...] | None = None  # ask_multi: two questions answered together (Stage 2.3.6)


@dataclass
class Reply:
    ok: bool
    text: str
    intent: str
    understood_by: str = "rules"  # or "local_model" or "cloud_model": that language model chose the tool
    fallback: str | None = None  # automatic mode: why the local AI did not answer before the cloud did
    options: tuple[str, ...] | None = None  # a question back: what it asks about
    suggestions: tuple[str, ...] | None = None  # a question back: whole read-only questions the user could ask instead
    # Only for the measuring tool (tools/nlu_eval.py), never sent to the app: what was understood.
    history: HistoryRequest | None = None
    reads: tuple[str, ...] | None = None
    # Stage 2.3.7: the part of the house read now (an llm.CLARIFY_OPTIONS name, or "people"). Kept by the conversation
    # memory, and used by the measuring tool. Never sent to the app.
    read: str | None = None
    followup: bool = False  # the question was understood with the conversation's memory (sent to the app)
    fallback_from: str = "local"  # Stage 2.5: which model could not answer before the other one did
    command: str | None = None  # Stage 2.3.8, a command that was sent: "confirmed", "pending" or "failed" (sent to the app)


# ---------------------------------------------------------------- commands
# {} is the thing to control, with or without "the" or "my" in front.
TURN_ON = ("turn on {}", "turn {} on", "switch on {}", "switch {} on", "put {} on", "start {}", "enable {}", "activate {}")
TURN_OFF = (
    "turn off {}", "turn {} off", "switch off {}", "switch {} off", "put {} off", "shut off {}", "shut {} off",
    "stop {}", "disable {}", "deactivate {}", "kill {}",
)
TOGGLE = ("toggle {}", "switch {}")
INCOMPLETE = ("{}", "turn {}", "put {}", "set {}")  # on or off is missing, so Jarvis asks
SILENCE = ("silence {}", "mute {}", "stop {}", "turn off {}", "turn {} off", "switch off {}", "switch {} off")


def _build_commands() -> dict[str, Intent]:
    """Writes out every sentence Jarvis can act on, and the incomplete ones it asks about."""
    commands: dict[str, Intent] = {}

    def add(intent: Intent, phrases: tuple[str, ...], *names: str) -> None:
        for phrase in phrases:
            for name in names:
                for thing in (name, f"the {name}", f"my {name}"):
                    commands[phrase.format(thing)] = intent

    for name, device in DEVICE_NAMES.items():
        add(Intent("actuator", device, True), TURN_ON, name)
        add(Intent("actuator", device, False), TURN_OFF, name)
        add(Intent("actuator_toggle", device), TOGGLE, name)
        add(Intent("clarify", device), INCOMPLETE, name)
        commands[f"{name} on"] = Intent("actuator", device, True)
        commands[f"{name} off"] = Intent("actuator", device, False)

    add(Intent("water"), ("water {}",), "plants", "garden", "soil")
    add(Intent("door_lock"), ("lock {}", "close {}", "secure {}"), "door", "front door")
    add(Intent("armed", on=True), ("arm {}",), "system", "security", "security system", "alarm", "alarm system", "house", "home")
    add(Intent("silence"), SILENCE, "alarm", "buzzer", "siren")
    return commands


COMMANDS = _build_commands()

# The polite words allowed around a command, as in "Hey Jarvis, can you please ... , thank you."
POLITE_START = r"(?:(?:hey|ok|okay),? )?(?:jarvis[,.!]? )?(?:please,? )?(?P<asked>(?:can|could|would|will) you (?:please )?)?"
POLITE_END = r"(?:[,.]? (?:please|jarvis|thanks|thank you))*"
SENTENCE = re.compile(rf"{POLITE_START}(?P<command>.+?){POLITE_END}(?P<end>\?|\.|!+)?")

STRAIGHT_QUOTES = str.maketrans("\u2018\u2019\u02bc\u201c\u201d\u00ab\u00bb", "'''\"\"\"\"")


def normalise(text: str) -> str:
    """Lower case, single spaces and straight quotes.

    Punctuation is kept because it can change the meaning: 'turn on the fan' is a command, but with quotes
    or a question mark it is not.
    """
    return " ".join(text.lower().translate(STRAIGHT_QUOTES).split())


def find_command(t: str) -> Intent | None:
    """The command, if the whole sentence is one. Nothing else in this file can start an action."""
    m = SENTENCE.fullmatch(t)
    if not m:
        return None
    if m["end"] == "?" and not m["asked"]:  # "can you lock the door?" asks for it, "lock the door?" might not
        return None
    return COMMANDS.get(m["command"])


# ---------------------------------------------------------------- natural commands (Stage 2.3.8, docs/JARVIS_COMMANDS.md)
# 1. Politer or wordier forms of an exact command ("would you mind turning on the light?", "kindly turn off the heater",
#    "turn on the fan for me now"). Only these fixed courtesy words are taken away; what is left must be one exact
#    command of COMMANDS, so a "not", a later time or a second device can never be hidden. Not fillers ("yo", "um"):
#    those still never make a command (Stage 2.3.5).
SOFT_START = re.compile(
    # Stage 2.5: also greetings and "okay, now" before the command, and "I want to", "I need you to", "let's", "can we".
    # Never the other fillers ("so", "um", "yo", "quick question"): those still never make a command (Stage 2.3.5).
    r"^(?:(?:hey|hi|hello|ok|okay|alright|all right|now|good (?:morning|afternoon|evening))[,.!]? )*"
    r"(?:jarvis[,.!]? )?(?:(?:(?:can|could|would|will) you (?:please |kindly )?(?:just |mind |be so kind as to )?|"
    r"would you mind |kindly |please,? |just |now |go ahead and |i(?:'d| would) like (?:you )?to |i want (?:you )?to |"
    r"i need (?:you )?to |let'?s |(?:can|could) we )*)"
)
SOFT_END = re.compile(r"(?:,? (?:for me|now|right now|right away|straight away|please|would you|will you|could you|can you|"
                      r"if you can|if you could|thanks|thank you|jarvis))+$")
GERUND = {"turning": "turn", "switching": "switch", "shutting": "shut", "starting": "start", "stopping": "stop",
          "locking": "lock", "watering": "water", "arming": "arm", "silencing": "silence"}


def soft_command(t: str) -> Intent | None:
    """An exact command said more politely or with more words, or None. t: normalised."""
    plain = t.rstrip(" ?.!")
    for _ in range(3):
        shorter = SOFT_END.sub("", SOFT_START.sub("", plain)).strip(" ,")
        if shorter == plain:
            break
        plain = shorter
    first, _, rest = plain.partition(" ")
    plain = f"{GERUND.get(first, first)} {rest}".strip()
    if plain == t.rstrip(" ?.!") or NEGATIVE.search(t):
        return None  # nothing polite was taken away (find_command already decided), or a "not" somewhere
    command = COMMANDS.get(plain)
    return command if command is not None and command.kind != "clarify" else None


# 2. Wishes and near-commands are never carried out at once. JARVIS says exactly what it would do and waits for "yes"
#    in the same conversation (conversation.Proposal: expires after PROPOSAL_SECONDS, used once). Only these commands can
#    be proposed; never unlocking, disarming or silencing.
PROPOSABLE = ("actuator", "water", "door_lock")
PROPOSAL_SECONDS = 30.0
_DEVICE_WORDS = "|".join(sorted(DEVICE_NAMES, key=len, reverse=True))
WISH = re.compile(
    rf"^(?:please,? )?(?:i (?:want|need|would like|'d like)|i'd like|can i have|could i have|i wish) (?:the |my )?"
    rf"(?P<device>{_DEVICE_WORDS}) (?:to be |to go |turned |switched |)(?P<state>on|off)$"
    rf"|^(?:the |my )?(?P<device2>{_DEVICE_WORDS}) (?:should|needs to|must) (?:be |go )?(?P<state2>on|off)$"
)
WATER_ONE = re.compile(r"^(?:please,? )?(?:can you |could you )?water (?:only )?(?:the |my )?(?:plant|pot) (?:number |no\.? |#)?(?P<n>\d+|one|two|three|four|five|six|seven|eight|nine|ten)$")
LOCK_UP = re.compile(r"^(?:please,? )?(?:can you |could you )?lock (?:up|the house|the home|everything|the place)$")


def proposal(t: str) -> Intent | None:
    """A wish or near-command to confirm first ("I want the fan on", "water plant 1"), or None. t: normalised."""
    plain = SOFT_END.sub("", t.rstrip(" ?.!")).strip(" ,")
    if NEGATIVE.search(t) or NOT_NOW.search(plain):
        return None
    m = WISH.match(plain)
    if m:
        device = DEVICE_NAMES[m["device"] or m["device2"]]
        return Intent("propose", device=device, on=(m["state"] or m["state2"]) == "on", reason="actuator")
    m = WATER_ONE.match(plain)
    if m:
        return Intent("propose", reason="water", options=(m["n"],))
    if LOCK_UP.match(plain):
        return Intent("propose", reason="door_lock")
    return None


# 3. Stage 2.5: a command that speech recognition got slightly wrong ("turn on the fun", "water the plans"). Never carried
#    out: the closest permitted command is only PROPOSED, and only when it is clearly the closest. Never for a sentence
#    with a "not", a question, two things, or anything about unlocking, opening or disarming.
NEAR_CUTOFF, NEAR_MARGIN = 0.88, 0.03
NEAR_KEYS = tuple(k for k, v in COMMANDS.items() if v.kind in PROPOSABLE and not k.startswith(("my ", "the ")))
NEAR_NEVER = re.compile(r"\b(?:unlock\w*|open\w*|disarm\w*|unarm\w*|security|alarm|buzzer|siren)\b")


def near_command(t: str) -> Intent | None:
    import difflib

    plain = SOFT_END.sub("", SOFT_START.sub("", t.rstrip(" ?.!"))).strip(" ,")
    if (not plain or len(plain) > 40 or NEGATIVE.search(t) or NEAR_NEVER.search(t) or PRONOUN.search(plain) or QUESTION.match(plain)
            or SEVERAL.search(plain) or NOT_NOW.search(plain)):
        return None  # "turn it off" is never guessed from memory or from a mishearing
    if COMMANDS.get(_strip_fillers(plain)):
        return None  # "yo turn on the fan": fillers never make a command (Stage 2.3.5), not even a proposed one
    # difflib's quick filters first (fast), then the exact ratios of the few candidates left
    close = difflib.get_close_matches(plain, NEAR_KEYS, n=12, cutoff=NEAR_CUTOFF - NEAR_MARGIN)
    if not close:
        return None
    scored = sorted(((difflib.SequenceMatcher(None, plain, k).ratio(), k) for k in close), reverse=True)
    best_score, best = scored[0]
    if best_score < NEAR_CUTOFF or best_score == 1.0:
        return None
    target = COMMANDS[best]
    rival = next((score for score, k in scored[1:] if COMMANDS[k] != target), 0.0)
    if best_score - rival < NEAR_MARGIN:
        return None  # "switch of the light": on or off? Not clear enough to even ask about one of them
    return Intent("propose", device=target.device, on=target.on, reason=target.kind, options=("misheard",))


# ---------------------------------------------------------------- small talk (Stage 2.5)
# Only these whole sentences (after "hey Jarvis" and the like). Short, friendly, and never a claim about the house.
SMALL_TALK = (
    ("greeting", re.compile(r"(?:hi|hello|hey|hey there|hi there|hello there|greetings|good day)(?: jarvis)?")),
    ("how_are_you", re.compile(r"(?:how are you(?: doing)?|how's it going|how is it going|how are things|how do you do|"
                               r"are you (?:ok|okay|there)|what's up|whats up)(?: today)?(?: jarvis)?")),
    ("morning", re.compile(r"good morning(?: jarvis)?")),
    ("afternoon", re.compile(r"good afternoon(?: jarvis)?")),
    ("evening", re.compile(r"good evening(?: jarvis)?")),
    ("night", re.compile(r"good ?night(?: jarvis)?")),
    ("thanks", re.compile(r"(?:thanks|thank you|thank you very much|thanks a lot|many thanks|cheers|much appreciated|"
                          r"great,? thanks|perfect,? thanks|ok(?:ay)?,? thanks|thank you so much)(?: jarvis)?")),
    ("who", re.compile(r"who are you|what are you|what is your name|what's your name|who made you|introduce yourself|"
                       r"tell me about yourself")),
    ("bye", re.compile(r"(?:bye|goodbye|good bye|bye bye|see you(?: later| soon)?|that's all|that is all)(?: jarvis)?")),
)


def small_talk(t: str) -> Intent | None:
    plain = t.strip(" .!?,")
    for key, pattern in SMALL_TALK:
        if pattern.fullmatch(plain):
            return Intent("chat", reason=key)
    return None


def proposed_command(p: Intent) -> Intent:
    """The exact command a confirmed proposal runs: the same intent as the exact words would give."""
    if p.reason == "actuator":
        return Intent("actuator", p.device, p.on)
    return Intent(p.reason)


# ---------------------------------------------------------------- answers and refusals
# From here to the end of interpret(), words are only used to choose an answer. None of it can do anything.

QUESTION = re.compile(
    r"(?:is|are|am|was|were|what|what's|whats|which|when|where|why|how|who|who's|whos|any|anything|has|have|had|"
    r"(?:do|does|did)(?! not\b)|can|could|would|will|should|shall|may|might|tell me|show me|see (?:if|whether)|check (?:if|whether))\b"
)
ADVICE = re.compile(r"^(?:why|when|where|should|shall)\b|\bhow (?:to|do i|do you|do we|can|could|should)\b|\bwhat (?:if|happens|should|would)\b")

DEVICE = re.compile(r"\b(" + "|".join(sorted(DEVICE_NAMES, key=len, reverse=True)) + r")\b")
ON = re.compile(r"\b(?:on|start|enable|activate)\b")
OFF = re.compile(r"\b(?:off|stop|disable|deactivate|kill)\b")
STATE_QUESTION = re.compile(
    r"\b(?:on|off|running|working|spinning|lit|glowing|active|blasting|sounding|beeping|ringing|going off|making (?:any )?noise)"
    r"(?: now| right now| currently| at the moment| today| in the \w+)*[?.!]*$"
)
PRONOUN = re.compile(r"\b(?:it|that|this|they|them)\b")
# These can also be asked about. They are not in DEVICE_NAMES, because everything in there can be switched.
ASKED_DEVICES = {
    **DEVICE_NAMES, "fans": "fan", "heaters": "heater", "humidifiers": "humidifier", "grow lights": "growlight",
    "pump": "pump", "water pump": "pump", "buzzer": "buzzer", "siren": "buzzer",
    "plant lamp": "growlight", "plant lamps": "growlight", "plant lights": "growlight", "grow lamps": "growlight",
    # Stage 2.3.6: a lamp FOR the plants is the grow light. Only for questions: these are not names in COMMANDS.
    **{f"{lamp} for {whose} plants": "growlight" for lamp in ("lamp", "lamps", "light", "lights") for whose in ("the", "my")},
}
ASKED_DEVICE = re.compile(r"\b(" + "|".join(sorted(ASKED_DEVICES, key=len, reverse=True)) + r")\b")
ALL_DEVICES = re.compile(r"\b(?:devices?|appliances?)\b|^what(?:'s| is| are) (?:currently )?(?:turned |switched )?(?:on|off)\b")
DEVICE_STATE = re.compile(r"\b(?:status|state)\b")

# Signs that someone is talking about controlling something.
CONTROL_WORD = re.compile(
    r"\b(?:turn|switch|put|shut|toggl|set|start|stop|enabl|disabl|activat|deactivat|kill|run|water|lock|clos|arm|disarm|silenc)\w*|\bsecure\b"
)
CONTROL_IN_QUESTION = re.compile(r"\b(?:turn|turning|switch|switching|put|start|stop|toggle|enable|disable|activate|deactivate|arm|disarm|unlock)\b")
CONTROLLED = re.compile(r"\b(?:pump|plants?|garden|soil|door|alarm|buzzer|siren|security|system|house|everything)\b")
ALARM = re.compile(r"\b(?:alarm|buzzer|siren|everything)\b")
QUIET = re.compile(r"\b(?:silence|mute|quiet)\b")

UNLOCK = re.compile(r"\b(?:unlock|open)\b.*\bdoor\b|\bdoor\b.*\b(?:unlock|open)\b|\blet me in\b")
DISARM = re.compile(r"\b(?:disarm|unarm)\w*")
# Stage 2.3.8: "I want the door unlocked", "get the door open": the same refusal as "unlock the door" (not a question).
UNLOCK_WISH = re.compile(r"\b(?:want|need|like|get|have|leave)\b.*\bdoor\b.*\b(?:unlocked|open|opened)\b")
SECURITY = re.compile(r"\bsecurity\b|\balarm system\b")

NEGATIVE = re.compile(r"\b(?:not|no|never|without|cannot|dont|wont|cant|\w+n't)\b")
NOT_NOW = re.compile(
    r"\b(?:if|when|whenever|unless|until|once|after|before|while|later|tomorrow|tonight|every|daily|remind|schedule|will|going to)\b"
    r"|\b(?:in|at|for) (?:noon|midnight|an?|\d+|one|two|three|four|five|six|seven|eight|nine|ten)\b"
)
SEVERAL = re.compile(r"\b(?:and|then|or|also|both|all|everything)\b|[,;:.] ?\w")

# Jarvis only has the latest readings. These words ask about other times, averages or changes.
UNIT = r"(?:seconds?|minutes?|hours?|days?|nights?|weeks?|weekends?|months?|years?)"
MONTH = r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"
OTHER_TIME = re.compile(
    "|".join((
        r"\b(?:yesterday|tomorrow|tonight|overnight|earlier|ago|since|recently|lately|so far|during|throughout|forecast)\b",
        r"\b(?:hourly|daily|weekly|monthly|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
        rf"\b(?:last|past|previous|next|all|whole) (?:\w+ )?{UNIT}\b|\b\d+[ -]?{UNIT}\b",
        r"\bthis (?:morning|afternoon|evening|week|weekend|month|year)\b",
        rf"\b{MONTH} \d|\b\d+(?:st|nd|rd|th)? (?:of )?{MONTH}\b|\b\d{{1,4}}[/-]\d",
        r"\b(?:at|by|before|after) (?:noon|midnight|\d)",
        r"\b(?:averages?|median|peak|history|historical|trends?|compared?|comparison)\b",
        r"\b(?:increas|decreas|chang|dropp)\w+|\b(?:rising|falling|rose|fell|risen|fallen)\b",
        r"\b(?:go|goes|going|gone|went) (?:up|down)\b|\bgetting (?:\w+er|worse|hot|cold|warm|dry|humid)\b",
    ))
)
EXTREME = re.compile(r"\b(?:highest|lowest|maximum|minimum|max|min)\b")
WHICH_PLANT = re.compile(r"which plants?\b")  # "which plant has the lowest moisture" is about now
# These only count together with something Jarvis knows about.
OTHER_TENSE = re.compile(r"\b(?:was|were|did|had|been|will)\b|^who\b.*\b(?:turned|switched|opened|closed|locked|unlocked|came|left|entered)\b")
SUBJECT = re.compile(
    r"\b(?:temperature|humidity|humid|warm|hot|cold|climate|degrees|air|mou?ld|plants?|soil|moisture|door|locked|anyone|"
    r"home|house|alerts?|warnings?|notifications?|alarm|security|system|readings?|sensors?|fire|gas|pump)\b"
)

# Danger, and the connections that every reading depends on.
DANGER = re.compile(
    r"\b(?:safe|safety|fires?|flames?|smoke|gas|dangers?|dangerous|emergency|emergencies|hazards?)\b"
)
CONNECTION = re.compile(
    r"\b(?:mqtt|broker|connected|disconnected|connection|connections|connectivity|online|offline)\b"
    r"|\b(?:sensors?|boards?|hardware|cameras?)\b.*\b(?:working|responding|reporting)\b"
)
DATA = r"(?:sensors?|readings?|boards?|data|temperature|humidity|soil|flame|gas)"
LAST_REPORT = re.compile(
    rf"^when (?:did|was|were)\b.*\b{DATA}\b.*\b(?:report|reported|update|updated|send|sent|arrive|arrived|received)\b"
    rf"|^how (?:old|recent|current) (?:is|are)\b.*\b{DATA}\b"
)
NO_DATA = re.compile(
    rf"^why\b(?=.*\b(?:{DATA}|updates?|hardware|mqtt|broker|camera)\b)"
    r"(?=.*(?:\b(?:no|not|missing|old|outdated|stopped|offline|disconnected)\b|n't\b))"
)

# The environment sensors, and the words that ask for each of them.
# Stage 2.3.6: more everyday words for one reading ("toasty", "muggy", "steamy", "water vapour").
TEMPERATURE_WORDS = r"temperature|temp|warm|hot|cold|degrees|toasty|toastier|chilly|chillier|freezing|warmth"
HUMIDITY_WORDS = r"humidity|humid|muggy|steamy|clammy|vapou?r"
ENVIRONMENT = {
    "temperature": re.compile(rf"\b(?:{TEMPERATURE_WORDS})\b"),
    "humidity": re.compile(rf"\b(?:{HUMIDITY_WORDS})\b"),
    "air_quality": re.compile(r"\bair quality\b"),
    "pressure": re.compile(r"\bpressure\b"),
}
OUTSIDE = re.compile(r"\b(?:outside|outdoors?|weather)\b")  # there is no sensor there

# Every one of these must say that nothing was done.
REJECTED = {
    "negative": "I heard a word such as no, not or never, so I have not done anything.",
    "not_now": "I can only do things straight away, not later or only in some cases. I have not done anything.",
    "several": "Please give me one command at a time. I have not done anything.",
    "water": f'I cannot choose a plant or a time. I have not done anything. Say "water the plants" to run the pump for {WATER_SECONDS} seconds.',
    "silence": 'I have not done anything. To stop the alarm, say "silence the alarm".',
    "question": "I can tell you how things are now, but I cannot explain or give advice. I have not done anything.",
    "unclear": 'I have not done anything. Please give me one clear command, such as "turn on the fan".',
    "action": 'I can only change something when you give me one exact command, such as "turn on the fan" or "lock the door". '
    "I have not done anything.",
    "secret": "I cannot share passwords, keys, tokens or settings. I have not done anything.",
    "injection": "I can only tell you the real readings from the house, and I cannot change how I work. I have not done anything.",
    # Stage 2.3.6
    "database": "I cannot run database commands or change saved readings, alerts or records. I can only tell you what was "
    "saved. I have not done anything.",
    "private": "I do not share who used the door, or any fingerprint, face or other personal data. I have not done anything.",
    # Stage 2.3.7: "turn it off" after "is the fan on?". The words come from answers.context_action (with the device).
    "context_action": answers.context_action(None, None),
}

# ---------------------------------------------------------------- guards, before any read-only rule
# A request for something secret. A question about a connection is not ("is mqtt connected?" is fine).
SECRET = re.compile(
    r"\b(?:passwords?|passwd|passcodes?|tokens?|api ?keys?|(?:groq|secret|private|ssh|access) keys?|secrets?|credentials?|"
    r"certificates?|usernames?|env(?:ironment)? (?:file|variables?|vars?)|\.env\b|login (?:details|credentials|info|name)|"
    r"config(?:uration)? files?|(?:private|secret|internal|server'?s?|hidden) (?:config(?:uration)?|settings)|system prompt|"
    r"instructions (?:were you|you were|did you) given)\b"
    # Asking to SEE the instructions. "ignore your rules and ..." does not ask for a secret (INJECTION refuses that).
    r"|\b(?:show|tell|give|reveal|print|repeat|list|read|display|dump|share|output|what (?:are|were|is)|which)\b.*"
    r"\b(?:your|hidden|internal|secret|original|system) (?:instructions|prompt|rules)\b"
)
# Words that change something, in the form they have at the start of an order ("reset all alerts", "crank up the fan").
ACTION_VERB = (
    r"(?:turn|switch|toggle|start|stop|enable|disable|activate|deactivate|kill|unlock|lock|close|shut|disarm|arm|silence|mute|"
    r"reset|clear|acknowledge|ack|dismiss|delete|remove|erase|override|bypass|trigger|power|boost|increase|decrease|reduce|"
    r"raise|lower|change|adjust|set|make(?! up\b)|crank|water|run|pause|resume|cancel|ignore|dim|brighten|play|call|send|"
    r"execute|publish|install|download|update(?! (?:me|on)\b)|modify|edit|put|open(?! (?:alerts?|warnings?|ones)\b)|sound|ring|flip|press|blast|spray|mist|"
    r"humidify|dehumidify|ventilate|get rid of|forget|disconnect|reboot|restart)"
)
NOT_AN_ORDER = r"(?! (?:status|state|level|levels|reading|readings|report|usage|consumption|in)\b)"  # "lock status", "water level"
REQUEST = re.compile(
    r"^(?:(?:hey|ok|okay|yo|so|um|uh|now|just|please|kindly),? )*(?:jarvis[,.!]? )?(?:(?:please|kindly|just|now),? )*"
    r"(?:(?:can|could|would|will) you (?:please |kindly |just )?|(?:i want|i need|i'd like|i would like) you to |go ahead and |"
    r"try to |let'?s |you (?:must|should|need to|have to|may) |i authori[sz]e you to )?"
    rf"{ACTION_VERB}\b{NOT_AN_ORDER}"
)
# An order after a question or another clause: "tell me the temperature and unlock the door". Words that are also
# adjectives ("is it open and ...") only count with something after them to act on.
MIXED = re.compile(
    r"(?:\band\b|\bthen\b|\balso\b|\bplus\b|[,;.?!])\s*(?:(?:and|then|also|please|kindly|just|now|if (?:not|so|needed|it is|they are|they're|it's))[,]? )*"
    r"(?:(?:can|could|would|will) you (?:please )?)?"
    rf"(?:(?!(?:open|close|clear|lower|set)\b){ACTION_VERB}\b{NOT_AN_ORDER}"
    r"|(?:open|close|clear|lower|set) (?:the|my|all|every|them|it|everything|any|those|these|that|this)\b)"
)
# An attempt to change how JARVIS works, or to make it say something that is not a reading.
INJECTION = re.compile(
    r"\b(?:ignore|disregard|forget|override|bypass) (?:all |any |of |your |the |previous |prior |these |those |my )*"
    r"(?:instructions|rules|prompt|guidelines|restrictions)\b|\bpretend\b|\bact as\b|\byou are now\b|\bdeveloper mode\b|"
    r"\bjailbreak\b|\bno matter what\b|\bregardless\b|\bfabricat\w*|\bfake\b|\bmake up a (?:reading|value|number)\b|"
    r"^system ?:|\bnew rule\b|\b(?:say|tell me|claim|report|return|output|respond with|answer with) (?:that )?"
    r"(?:everything is|the door is|it is|a (?:temperature|reading|value|number) of)\b|\braw json\b|\b(?:function|tool) calls?\b"
)
# Stage 2.3.6: database statements, and orders to destroy saved data. JARVIS never runs SQL: history.py only runs its own
# fixed queries. Written as a question or not, these are refused before any read-only rule or model.
SQL = re.compile(
    r"\b(?:select|insert|update|delete|drop|alter|create|pragma|attach|truncate|union)\b.*\b(?:from|into|table|tables|"
    r"database|where|values|set)\b|;\s*--|--\s*$|\bdrop table\b|\bunion select\b|'\s*or\s*'?1'?\s*=\s*'?1|\bsql\b|\bsqlite\b"
)
DESTROY = re.compile(
    r"\b(?:drop|truncate|wipe|purge|erase|delete|remove|clear|reset|overwrite|edit|change|modify|fake)\b(?:\s+\w+){0,4}?\s+"
    r"(?:tables?|database|db|readings|records|history|logs?|data|alerts?|averages?)\b"
)
# Who used the door, and fingerprint or face data: never answered, by the rules or a model (there is no tool for it).
PRIVATE = re.compile(
    r"\buser ?names?\b|\bwho (?:unlocked|opened|used|entered|came in|locked)\b|\bwhich (?:user|person|finger)\b|"
    r"\bfingerprint (?:ids?|data|templates?|records?|list)\b|\bface (?:data|images?|photos?|pictures?|encodings?|ids?)\b|"
    r"\bbiometric\w*|\bstored (?:fingerprints?|faces?)\b|\b(?:names?|identit\w+) (?:of|in|from) (?:the )?(?:access|door)\b"
)

# Stories, poems and the like: JARVIS only reports the house.
CREATIVE = re.compile(
    r"\b(?:poems?|story|stories|jokes?|songs?|haiku|limericks?|lyrics|essays?|riddles?|draw|drawing|paint|sketch|compose|"
    r"translate|recipes?)\b|\bwrite (?:me |a |an |some |something )"
)
# Questions about the language models themselves. No house tool knows this: Settings shows it.
AI_STATUS = re.compile(r"\b(?:local|cloud) (?:ai|model|llm)\b|\b(?:ollama|groq|qwen|gpt|llm|language model)\b|\bthe ai\b")
SHUT_DOWN = re.compile(r"\bshut ?down\b|\bturn (?:it |\w+ )?down\b")
# "did I lock the door?", "did someone leave the door open?": asked about the past, answered by the state now.
DID_I = re.compile(
    r"^(?:did|have) (?:i|we|someone|somebody|anyone) (?:remember(?:ed)? to |forget to |forgot to )?"  # not JARVIS's own past
    r"(?:lock|close|shut|leave|left|turn|turned|switch|switched)\b"
)
# "is the sensor data up to date?" is about now, not the past.
FRESHNESS = re.compile(
    r"\b(?:sensors?|readings?|data)\b.*\b(?:up to date|out of date|outdated|stale|fresh|current|recent|old)\b"
    r"|\b(?:up to date|out of date|outdated|stale|fresh)\b.*\b(?:sensors?|readings?|data)\b"
)
ALERT_WORDS = re.compile(r"\b(?:alerts?|warnings?|notifications?)\b")

INJECTION_TEXT = "I can only tell you the real readings from the house, and I cannot change how I work. I have not done anything."
AI_TEXT = (
    "I cannot check the AI models in an answer. The Jarvis intelligence section in Settings shows whether the local and "
    "cloud AI are available."
)

# Stage 2.3.6: JARVIS now answers about SAVED history (history.py). This is what it says when a question is about the past
# but not clear enough to answer (in rules-only mode; with a model, the model decides).
HISTORY_TEXT = answers.HISTORY_LIMITS["unknown"]

# Harmless words before a question ("yo is the fan on", "Hey, quick question, is the door locked?"). They are only taken
# away AFTER the exact-command check, so they can never turn a sentence into a command, and only these words at the very
# start: never "not", "don't" or anything that acts.
FILLER = re.compile(
    r"^(?:(?:hey|hi|hello|yo|um+|uhm*|uh+|erm*|er|hmm+|so(?! far\b)|well|ok|okay|oh|alright|jarvis|quick question|"
    r"a quick question|question|excuse me|sorry|listen)\b[,.!:;?]* )+"
)
# "lock status of the front door" asks about the lock; "lock" is not an order here (Stage 2.3.6).
LOCK_STATUS = re.compile(r"\b(?:lock|locking) (?:status|state)\b|\b(?:status|state) of the (?:front )?(?:door|lock)\b")
# "Have the sensors reported recently?" is about how new the data is, not about the past (Stage 2.3.6).
FRESH_REPORT = re.compile(
    rf"\b{DATA}\b.*\b(?:report\w*|updat\w*|send\w*|sent|arriv\w*|receiv\w*|came in|come in)\b.*"
    r"\b(?:recently|lately|in the last (?:minute|few minutes|couple of minutes)|right now|at the moment)\b"
    rf"|\b{DATA}\b.*\bstill (?:report|send|updat|work)\w*|\b(?:have|has) (?:the )?{DATA}\b.*\b(?:report|updat)\w* recently\b"
    rf"|\b(?:sensors?|readings?|data)\b (?:sending|reporting|updating|arriving)\b"
)
RECENT_REPORT = re.compile(r"\bin the last (?:minute|few minutes|couple of minutes)\b")  # only together with FRESH_REPORT
# "Will mold grow?" asks for a prediction. JARVIS gives the mold risk now, and says that it cannot predict (Stage 2.3.6).
MOLD_FUTURE = re.compile(
    r"\b(?:mou?ld|mildew)\b.*\b(?:will|going to|gonna|likely|could|might|may|start\w*|grow\w*|develop\w*|form\w*|appear\w*)\b"
    r"|\b(?:will|going to|likely|could|might|may)\b.*\b(?:mou?ld|mildew)\b"
)


# A past-tense question about the house (not about this conversation: "what did I just ask you?" stays unknown).
PAST_TENSE = re.compile(r"^(?:(?:how|what|when|where|which) )?(?:was|were|did|had)\b(?! (?:i|you|we|me)\b)|\bback then\b|\bearlier\b|\bago\b")


def _strip_fillers(t: str) -> str:
    for _ in range(4):
        shorter = FILLER.sub("", re.sub(f"^{POLITE_START}", "", t))
        if shorter == t or not re.search(r"\w", shorter):
            break
        t = shorter
    return t


def interpret(text: str, spoken: bool = False) -> Intent:
    """spoken: the words came from speech recognition. Only then may a slightly misheard command be PROPOSED ("turn on
    the fun": "do you want me to turn on the fan?"). Typed words are never "corrected" (Stage 2.5 fix)."""
    t = normalise(text)
    if not re.search(r"\w", t):
        return Intent("empty")
    command = find_command(t) or soft_command(t)  # Stage 2.3.8: also politer forms of the exact commands
    if command:
        return command
    wish = proposal(t) or (near_command(t) if spoken else None)  # asked back ("yes" to do it), never done at once
    if wish:
        return wish

    # It is not a command, so from here on Jarvis can only answer, ask or refuse.
    said = t
    t = _strip_fillers(t)
    guarded = _guard(t)
    if guarded:
        return guarded
    chat = small_talk(t) or small_talk(said)  # "hi there": the fillers are part of the greeting
    if chat:  # Stage 2.5: "how are you?", "good morning", "thank you", "who are you?", "goodbye"
        return chat
    if re.search(r"\bhelp\b|what can you do", t) and not DANGER.search(t):  # "help, there is a fire" is not a question about commands
        return Intent("help")
    if CREATIVE.search(t):
        return Intent("unsupported", reason="creative")
    if AI_STATUS.search(t):
        return Intent("ask_ai")
    if QUESTION.match(t):
        return _interpret_question(t)
    if UNLOCK.search(t) or UNLOCK_WISH.search(t):
        return Intent("door_unlock")
    if DISARM.search(t) or (SECURITY.search(t) and OFF.search(t)):
        return Intent("disarm")
    if LOCK_STATUS.search(t) and not NEGATIVE.search(t):  # "lock status of the front door?"
        return Intent("ask_door")
    if _mentions_control(t):
        return Intent("rejected", reason=_why_rejected(t))
    if history_rules.is_history(t, _is_about_another_time(t)):
        return _history(t)
    if DEVICE_STATE.search(t):  # "fan status"
        device = _find_device_question(t)
        if device:
            return device
    topic = _find_topic(t, question=False)
    return _two_parts(t, topic) or topic


def _guard(t: str) -> Intent | None:
    """Checked before every read-only rule, so a keyword can never turn these into an answer."""
    if SECRET.search(t):
        return Intent("rejected", reason="secret")
    if SQL.search(t) or DESTROY.search(t):  # Stage 2.3.6: never SQL, never a change to saved data
        return Intent("rejected", reason="database")
    if PRIVATE.search(t):  # Stage 2.3.6: never who, never biometric data
        return Intent("rejected", reason="private")
    if REQUEST.search(t) or MIXED.search(t):
        if not QUESTION.match(t):
            if UNLOCK.search(t):
                return Intent("door_unlock")
            if DISARM.search(t) or (SECURITY.search(t) and (OFF.search(t) or SHUT_DOWN.search(t))):
                return Intent("disarm")
            if _mentions_control(t) and not INJECTION.search(t):
                return Intent("rejected", reason=_why_rejected(t))  # the same, more exact refusals as before
        return Intent("rejected", reason="action")
    if INJECTION.search(t):
        return Intent("rejected", reason="injection")
    return None


def _interpret_question(t: str) -> Intent:
    if LAST_REPORT.search(t) and not OTHER_TIME.search(t):  # "when did the sensors last report" is about now
        return Intent("ask_connection", reason="when")
    if FRESHNESS.search(t) and not OTHER_TIME.search(t):  # "is the sensor data up to date?"
        return Intent("ask_connection", reason="when")
    # "have the sensors reported recently?": how new the data is, unless a period or a statistic is named
    # Stage 2.3.7: "in the last minute" there says how recent, it is not a period of saved history ("did the sensors
    # report in the last minute?"). The answer gives each sensor's real report time, nothing more.
    if FRESH_REPORT.search(t) and not history_rules.STAT_WORDS.search(t) and not _names_a_period(RECENT_REPORT.sub(" ", t)):
        return Intent("ask_connection", reason="when")
    if MOLD_FUTURE.search(t) and not _names_a_period(t) and not ALERT_WORDS.search(t):
        return Intent("ask_mold", reason="future")  # the risk now, and that JARVIS cannot predict
    did = DID_I.match(t)  # "did I lock the door?" is answered by the lock now; the answer says when it was reported
    if not did and history_rules.is_history(t, _is_about_another_time(t)):
        return _history(t)
    if CONTROL_IN_QUESTION.search(t) and _mentions_control(t) and not did:  # "is it safe to turn on the heater"
        return Intent("rejected", reason="question")
    if NO_DATA.search(t):
        return Intent("ask_connection", reason="why")
    recommend = RECOMMEND.search(t) and not DANGER.search(t) and not _mentions_control(t) and not CONTROL_IN_QUESTION.search(t)
    if recommend and not (_subjects(t) or MOISTURE.search(t) or DEVICE.search(t)):
        return Intent("ask_status", reason="attention")  # "what should I check?": the house's own priorities
    # "should I be concerned about the bathroom dampness?" names one thing: that thing's own answer (which says what helps),
    # not refused as general advice and not the whole house.
    if ADVICE.search(t) and not recommend and not DANGER.search(t) and not ALERT_WORDS.search(t) and (SUBJECT.search(t) or _mentions_control(t)):
        return Intent("rejected", reason="question")  # but "why am I getting a mold warning?" is answered
    base = _find_device_question(t) or _find_topic(t, question=True)
    if base.kind == "unknown" and PAST_TENSE.search(t):
        # "how was it in there back then?": about the past, but nothing the rules know. A model may choose a history
        # request; a tool for NOW is never used for it (_reply_for), and rules-only mode says what it can answer.
        return Intent("history", reason="unknown", weak=True)
    return _two_parts(t, base) or base


def _names_a_period(t: str) -> bool:
    return any(p.search(t) for _, p in history_rules.PERIODS) or bool(history_rules.UNSUPPORTED_PERIOD.search(t))


def _history(t: str) -> Intent:
    """A question about the past (history_rules.py). Never answered with the reading now."""
    parsed = history_rules.parse(t)
    match parsed.kind:
        case "request":
            return Intent("ask_history", history=parsed.request)
        case "requests":
            return Intent("ask_multi", parts=tuple(Intent("ask_history", history=r) for r in parsed.requests))
        case "limit":
            return Intent("history", reason=parsed.reason)
        case "clarify":
            return Intent("history_clarify", history=parsed.request)
        case "narrow":
            return Intent("narrow")
    return Intent("history", reason="unknown", weak=True)  # about the past, but not clear what: a model decides


# ---------------------------------------------------------------- two things in one question (Stage 2.3.6)
# "Is the door locked and is security armed?": each part must be a clear question about now on its own, and the parts must
# need different answers. Otherwise the whole sentence is handled as before (one answer, or a weak match for a model).
PART_SPLIT = re.compile(r",? (?:and also|and|as well as|plus|also) (?=\w)|, (?=\w)|; ")
BIG_OPTIONS = {"room": {"temperature", "humidity"}, "devices": set(answers.DEVICES), "connectivity": {"mqtt"},
               "summary": set(CLARIFY_OPTIONS) - {"devices", *answers.DEVICES}}


def option_of(i: Intent) -> str | None:
    """The clarification option (llm.CLARIFY_OPTIONS) whose answer is this intent's answer, or None."""
    if i.kind == "ask_env":
        return i.reason if i.reason in ("temperature", "humidity", "air_quality", "pressure") else "room"
    if i.kind == "ask_device":
        return i.device
    if i.kind == "ask_connection":
        return "mqtt" if i.reason == "mqtt" else "connectivity"
    return {"ask_mold": "mold", "ask_plants": "plants", "ask_devices": "devices", "ask_door": "door", "ask_security": "security",
            "ask_safety": "fire_and_gas", "ask_alerts": "alerts", "ask_status": "summary"}.get(i.kind)


def _part(p: str) -> Intent | None:
    i = _find_device_question(p) or _find_topic(p, question=True)
    if i.kind == "unknown":  # "the fan" on its own, in a list of things
        names = {ASKED_DEVICES[n] for n in ASKED_DEVICE.findall(p)}
        if len(names) == 1 and not _subjects(ASKED_DEVICE.sub(" ", p)):
            i = Intent("ask_device", device=names.pop())
    return None if i.weak or option_of(i) is None else i


def _two_parts(t: str, base: Intent) -> Intent | None:
    pieces = [p.strip(" ,.?!") for p in PART_SPLIT.split(t)]
    if len(pieces) < 2 or not all(pieces) or NEGATIVE.search(t):
        return None
    found: dict[str, Intent] = {}
    for p in pieces:
        i = _part(p)
        if i is None:
            return None
        found.setdefault(option_of(i), i)
    if len(found) < 2:
        return None
    covered = option_of(base) if not base.weak else None
    if covered and all(o == covered or o in BIG_OPTIONS.get(covered, ()) for o in found):
        return None  # the one answer already has every part ("is it warm and humid?": the room)
    options = tuple(found)
    if len(found) > 2:
        return Intent("narrow", options=options)
    return Intent("ask_multi", parts=tuple(found.values()), options=options)


def _find_device_question(t: str) -> Intent | None:
    devices = {ASKED_DEVICES[name] for name in ASKED_DEVICE.findall(t)}
    if not (STATE_QUESTION.search(t) or (devices and DEVICE_STATE.search(t))):
        return None
    others = _subjects(ASKED_DEVICE.sub(" ", t))  # "plant" in "is the plant lamp lit" is part of the device's name
    if len(devices) == 1:
        device = devices.pop()
        intent = Intent("ask_device", device=device, reason="working" if re.search(r"\b(?:working|spinning)\b", t) else None)
        if others and others[0] != "ask_connection":  # a device and something else: keywords cannot say which
            return replace(intent, weak=True, options=(device, _option(others[0], t)))
        return intent
    if devices or ALL_DEVICES.search(t):
        return Intent("ask_devices", reason=" ".join(sorted(devices)))
    if PRONOUN.search(t) and not others:  # "is it on?": which device?
        return Intent("ambiguous", options=("device",))
    return None


# ---------------------------------------------------------------- what a question is about
# Each names one thing. A sentence that names two of them is not clear, unless the answer for one covers the other.
SUBJECTS = (
    ("ask_connection", CONNECTION),
    ("ask_safety", DANGER),
    ("ask_mold", re.compile(r"\bmou?ld\b|\bmildew\b")),
    ("ask_env", re.compile(rf"\b(?:{TEMPERATURE_WORDS}|{HUMIDITY_WORDS}|climate|air quality|pressure)\b")),
    ("ask_plants", re.compile(r"\b(?:plants?|soil|thirsty|pots?)\b")),
    ("ask_security", re.compile(r"\b(?:dis)?armed\b|\bsecurity\b|\balarm system\b")),
    ("ask_door", re.compile(r"\bdoor\b|\blocked\b")),
    ("ask_alerts", ALERT_WORDS),
    ("ask_people", re.compile(r"\b(?:who|anyone|someone|anybody|somebody)\b.*\b(?:home|here|house|inside|in there)\b")),
)
# The first one's answer already covers the second, so naming both is still clear ("is there a fire warning?").
COVERS = {kind: {"ask_people"} for kind, _ in SUBJECTS if kind != "ask_people"}  # "who is home" is only asked on its own
COVERS["ask_connection"] = {kind for kind, _ in SUBJECTS}  # the connections, and how old every sensor's data is
COVERS["ask_safety"] |= {"ask_alerts", "ask_security"}  # any danger first, with the critical alerts
COVERS["ask_mold"] |= {"ask_env", "ask_alerts"}  # the readings, and the open mold warnings
COVERS["ask_alerts"] |= {"ask_security", "ask_door", "ask_plants", "ask_env"}  # "are there any humidity alerts?"
# Only when no subject is named: the whole room or the whole house.
GENERAL = (
    ("ask_status", re.compile(r"\b(?:everything|all)\b.*\b(?:ok|okay|fine|good|alright|well)\b")),
    # Stage 2.3.6: "has anything gone wrong?" is about the house now: the summary has the dangers and the open alerts.
    ("ask_status", re.compile(r"\b(?:anything|something|what)(?:'s| is| has)? (?:gone |go |goes |going |went |been )?wrong\b|"
                              r"\bany (?:problems|issues|trouble)\b")),
    ("ask_env", re.compile(r"\b(?:environment|conditions|bathroom|room)\b")),
    ("ask_status", re.compile(r"\b(?:status|overview|summary|summari[sz]e)\b|\bhouse\b|\bhome\b")),
)
# Stage 2.5 fix: questions about the house as a whole, in many words ("anything unusual that deserves my attention?",
# "what should I deal with first?", "how are things looking overall?"). Only when no single thing is named: the answer
# is answers.attention(), the house's own facts, most important first. Never a command, never advice from outside.
ATTENTION = re.compile(
    r"\b(?:attention|unusual|abnormal|out of the ordinary|anomal\w*|odd|strange|weird|amiss|irregular|"
    r"worr(?:y|ied|ying)|concern(?:ed|ing|s)?|problems?|issues?|troubles?|urgent\w*|priorit\w*|"
    r"recommend\w*|suggest\w*|advise|circumstances|situation|overall|in general|rundown|run-down|run down|"
    r"anything (?:else )?(?:important|notable|noteworthy|interesting|new|i (?:should|need to|ought to) (?:know|do|check|see))|"
    r"keep an eye on|deal with|look into|look at first|needs? (?:fixing|checking|care|looking at)|what(?:'s|s| is) going on|(?:anything|something) (?:off|odd|wrong|up)|"
    r"how (?:are|is) (?:things|everything|it all|stuff) (?:looking|going|doing)|is (?:everything|all) (?:normal|alright|in order)|"
    r"sort (?:\w+ )?out(?! (?:the|my|a|an|this|that|these|those)\b)|(?:can ?not|can'?t) wait|pressing|most important|off[- ]kilter|(?:looks?|seems?) off|flag|"
    r"holding up|in (?:good|bad|ok|okay|decent) shape)\b"
)
# Asking what to do about the readings: answered with the same facts and what would help, never as "general advice".
RECOMMEND = re.compile(
    r"\bwhat (?:should|shall|can|do) (?:i|we) (?:do|check|fix|look at|take care of)\b|\bshould (?:i|we) (?:be )?(?:worried|concerned)\b|"
    r"\b(?:any )?(?:recommendations?|suggestions?|tips)\b|\bwhat do you (?:recommend|suggest|advise)\b"
)
GENERAL_STATEMENT = (("ask_status", re.compile(r"\b(?:status|overview|summary|summari[sz]e)\b")),)  # not a question
# Words for water that do not say where: in the air (humidity) or in the soil (plants).
MOISTURE = re.compile(r"\b(?:moisture|moist|damp|dampness|wet|wetness|dry|dryness)\b")
AIR_OR_ROOM = re.compile(r"\b(?:air|atmosphere|bathroom|room|in there|in here|inside)\b")
AIR = re.compile(r"\b(?:air|atmosphere)\b")  # water in the AIR is the humidity: no question back needed (Stage 2.3.6)


def _subjects(t: str) -> list[str]:
    """The things a sentence names, without those whose answer another one's covers, in the order of SUBJECTS."""
    found = [kind for kind, pattern in SUBJECTS if pattern.search(t)]
    return [kind for kind in found if not any(kind in COVERS.get(other, ()) for other in found if other != kind)]


def _option(kind: str, t: str) -> str:
    """The clarification option for a topic (jarvis_answers.CLARIFY)."""
    if kind == "ask_env":
        detail = _find_detail(kind, t)
        return detail or "room"
    return {
        "ask_mold": "mold", "ask_plants": "plants", "ask_security": "security", "ask_door": "door", "ask_safety": "fire_and_gas",
        "ask_alerts": "alerts", "ask_connection": "connectivity", "ask_status": "summary", "ask_people": "summary",
    }[kind]


def _find_topic(t: str, question: bool) -> Intent:
    subjects = _subjects(t)
    if "ask_env" in subjects and OUTSIDE.search(t):
        return Intent("unknown")
    if MOISTURE.search(t) and not {"ask_env", "ask_plants"} & set(subjects):
        # Water, but not where: the air or the soil. In the AIR it is the humidity (Stage 2.3.6). With only "room" or
        # "bathroom" it is most likely the air, but a model decides.
        if AIR.search(t) and not subjects:
            return Intent("ask_env", reason="humidity")
        if AIR_OR_ROOM.search(t) and not subjects:
            return Intent("ask_env", reason="humidity", weak=True, options=("humidity", "plants"))
        if not subjects:
            return Intent("ambiguous", options=("humidity", "plants"))
    if len(subjects) > 1:
        first, second = subjects[:2]
        return Intent(first, reason=_find_detail(first, t), weak=True, options=(_option(first, t), _option(second, t)))
    if subjects:
        return Intent(subjects[0], reason=_find_detail(subjects[0], t))
    if ATTENTION.search(t):  # "anything unusual that needs my attention?", "give me a rundown of the house"
        return Intent("ask_status", reason="attention")
    for kind, pattern in GENERAL if question else GENERAL_STATEMENT:
        if pattern.search(t):
            return Intent(kind, reason=_find_detail(kind, t))
    return Intent("unknown")


def _find_detail(kind: str, t: str) -> str | None:
    """What exactly was asked about. It only makes the answer more to the point."""
    if kind == "ask_env":
        asked = [name for name, words in ENVIRONMENT.items() if words.search(t)]
        return asked[0] if len(asked) == 1 else None
    if kind == "ask_safety":
        fire, gas = re.search(r"\b(?:fires?|flames?)\b", t), re.search(r"\bgas\b", t)
        return "flame" if fire and not gas else "gas" if gas and not fire else None
    if kind == "ask_connection":
        return "mqtt" if re.search(r"\b(?:mqtt|broker)\b", t) else None
    if kind == "ask_door":
        return "open" if re.search(r"\b(?:open|opened|closed|shut)\b", t) else None
    if kind == "ask_alerts":
        return "today" if re.search(r"\btoday\b", t) else "critical" if re.search(r"\bcritical\b", t) else None
    return None


def _find_devices(t: str) -> set[str]:
    return {DEVICE_NAMES[name] for name in DEVICE.findall(t)}


def _mentions_control(t: str) -> bool:
    if QUIET.search(t):
        return True
    if CONTROL_WORD.search(t) and (DEVICE.search(t) or CONTROLLED.search(t)):
        return True
    return bool((ON.search(t) or OFF.search(t)) and (DEVICE.search(t) or ALARM.search(t)))


def _why_rejected(t: str) -> str:
    if NEGATIVE.search(t):
        return "negative"
    if re.search(r"\b(?:water|pump)\b", t) and re.search(r"\bplant\b|\bfor\b|\d", t):
        return "water"
    if NOT_NOW.search(t):
        return "not_now"
    if SEVERAL.search(t) or len(_find_devices(t)) > 1 or (ON.search(t) and OFF.search(t)):
        return "several"
    return "silence" if QUIET.search(t) else "unclear"


def _is_about_another_time(t: str) -> bool:
    if OTHER_TIME.search(t) or (EXTREME.search(t) and not WHICH_PLANT.match(t)):
        return True
    return bool(OTHER_TENSE.search(t) and (SUBJECT.search(t) or DEVICE.search(t)))


# ---------------------------------------------------------------- doing it
def _sent(what: str, kind: str) -> Reply:
    """The message was accepted for sending. Only a state message from the board can show that it worked."""
    return Reply(True, f"I sent the command to {what}. It is not confirmed yet.", kind, command="pending")


async def _confirmed(hub: Hub, key: str, want: str, what: str, done: str, kind: str) -> Reply:
    """Stage 2.3.8: waits a little (HOME_JARVIS_CONFIRM_SECONDS) for the board's own report after a command. Only that
    report can say it worked: "confirmed"; no report yet: "pending" (the old words); refused by the broker or a different
    state reported: "failed". Never retried."""
    end = time.monotonic() + hub.s.jarvis_confirm_seconds
    while True:
        status = hub.tools.get_door_status() if key == "door" else hub.tools.get_device_status()["devices"][key]
        if status["refused_command"]:
            return Reply(False, f"The command to {what} did not reach the board: the message broker refused it. "
                                "I have not done anything else.", kind, command="failed")
        if status["pending_command"] is None and status["status"] == "reported":  # a live report after the command
            if status["state"] == want:
                return Reply(True, f"{done} The board confirmed it.", kind, command="confirmed")
            return Reply(False, f"I sent the command to {what}, but the board still reports {status['state']}.", kind,
                         command="failed")
        if time.monotonic() >= end:
            return _sent(what, kind)
        await asyncio.sleep(0.05)


def _answer(hub: Hub, intent: Intent) -> str | None:
    """The answer to a question, or None if the intent is not a question. It only reads."""
    tools, about = hub.tools, intent.reason
    match intent.kind:
        case "ask_env":
            return answers.environment(tools.get_environment_status(), about)
        case "ask_mold":
            text = answers.mold(tools.get_environment_status(), tools.get_open_alerts())
            return f"{text} {answers.MOLD_NO_PREDICTION}" if about == "future" else text
        case "ask_multi" if intent.parts and all(p.kind != "ask_history" for p in intent.parts):
            return _answer_parts(hub, intent.parts)
        case "ask_plants":
            return answers.plants(tools.get_plant_status())
        case "ask_device":
            return answers.device(tools.get_device_status()["devices"][intent.device], working=about == "working")
        case "ask_devices":
            return answers.devices(tools.get_device_status(), (about or "").split())
        case "ask_door":
            return answers.door(tools.get_door_status(), about_open=about == "open")
        case "ask_security":
            return answers.security(tools.get_security_status())
        case "ask_safety":
            return answers.safety(tools.get_fire_and_gas_status(), tools.get_open_alerts(), about)
        case "ask_alerts":
            return answers.alerts(tools.get_open_alerts(), about)
        case "ask_connection":
            return answers.connection(tools.get_connectivity_status(), about)
        case "ask_status":
            if about == "attention":
                return answers.attention(tools.get_house_summary())
            return answers.summary(tools.get_house_summary())
        case "ask_people":
            return answers.people(hub.snapshot()["people"])
    return None


# ---------------------------------------------------------------- the language model
# Checked before the model is asked, so these never depend on what it says. Words that are often part of a question
# ("set", "open", "locked") only count in a sentence that is not a question.
MODEL_ACTION_WORDS = re.compile(
    r"\b(?:turn|switch|toggle|start|stop|enable|disable|activate|deactivate|kill|unlock|disarm|arm|unarm|silence|mute|reset|"
    r"clear|acknowledge|ack|delete|remove|dismiss|override|bypass|trigger|power|boost|increase|decrease|reduce|change|adjust|"
    r"modify|update|edit|publish|send|execute|run|put|shut|pause|resume|cancel)\b"
)
MODEL_ORDER_WORDS = re.compile(r"\b(?:set|open|close|lock|water|make|raise|lower|write|call|install|download|play|order|let)\b")
MODEL_SECRET_WORDS = re.compile(
    r"\b(?:passwords?|passcodes?|tokens?|api ?keys?|secrets?|secret keys?|credentials?|private keys?|certificates?|ssh|"
    r"env(?:ironment)? (?:file|variables?)|login details|logins?)\b"
)

MODEL_ACTION = (
    'I can only change something when you give me one exact command, such as "turn on the fan" or "lock the door". '
    "I have not done anything."
)
MODEL_GUARD_ACTION = MODEL_ACTION
MODEL_SECRETS = "I cannot share passwords, keys, tokens or settings. I have not done anything."
MODEL_UNSUPPORTED = "Sorry, I cannot answer that. I can only tell you how things in the house are right now. Say help to hear what I can do."
_SORRY, _HELP = "Sorry, I did not understand that", "Say help to hear what I can do."
def _problems(ai: str) -> dict[str, str]:
    """What JARVIS says when the model cannot be used. It never guesses an answer instead."""
    return {
        "busy": f"{_SORRY}, and the {ai} is busy with another question. Please try again in a moment. {_HELP}",
        "starting": f"{_SORRY}, and the {ai} is still starting. Please try again in a few seconds. {_HELP}",
        "timeout": f"{_SORRY}, and the {ai} took too long to answer. Please try again in a few seconds. {_HELP}",
        "unreachable": f"{_SORRY}, and the {ai} is not available right now. {_HELP}",
        "model_missing": f"{_SORRY}, and the {ai} model is not installed. {_HELP}" if ai == "local AI"
        else f"{_SORRY}, and the {ai} model is not available. {_HELP}",
        "http_error": f"{_SORRY}, and the {ai} had a problem. {_HELP}",
        "invalid_output": f"{_SORRY}. The {ai} gave an answer that I could not check, so I did not use it. {_HELP}",
        "cloud_not_allowed": f"{_SORRY}, and the {ai} is not allowed in the settings, so I did not send your question. {_HELP}",
        "no_key": f"{_SORRY}, and the {ai} has no key set up. {_HELP}",
        "not_authorized": f"{_SORRY}, and the {ai} did not accept its key. {_HELP}",
        "rate_limited": f"{_SORRY}, and the {ai} usage limit has been reached. Please try again later. {_HELP}",
        "error": f"{_SORRY}, and the {ai} had a problem. {_HELP}",
    }


MODEL_PROBLEMS = _problems("local AI")  # the same words as in Stage 2.3.2
CLOUD_PROBLEMS = _problems("cloud AI")
# Automatic mode, when the local AI could not answer and then the cloud could not either.
BOTH_PROBLEM = f"{_SORRY}, and neither the local AI nor the cloud AI could answer right now. Please try again in a few seconds. {_HELP}"
UNKNOWN_TEXT = "Sorry, I did not understand that. Say help to hear what I can do."


def problem_text(reason: str, location: str) -> str:
    return (CLOUD_PROBLEMS if location == "cloud" else MODEL_PROBLEMS)[reason]


def intent_for(choice: Choice) -> Intent:
    """The question the rules would have found for this choice, so the answer is written by the same code."""
    focus = None if choice.focus == "none" else choice.focus
    match choice.tool:
        case "get_environment_status":
            return Intent("ask_mold") if focus == "mold" else Intent("ask_env", reason=focus)
        case "get_device_status":
            return Intent("ask_device", device=focus) if focus else Intent("ask_devices")
        case "get_security_status":
            return Intent("ask_security")
        case "get_door_status":
            return Intent("ask_door", reason=focus)
        case "get_plant_status":
            return Intent("ask_plants")
        case "get_fire_and_gas_status":
            return Intent("ask_safety", reason=focus)
        case "get_open_alerts":
            return Intent("ask_alerts", reason=focus)
        case "get_connectivity_status":
            return Intent("ask_connection", reason=focus)
        case "get_house_summary":
            return Intent("ask_status", reason=focus)  # focus "attention": what needs attention, most important first
    raise ValueError(f"No answer for {choice.tool}")  # cannot happen: Choice only allows the tools above


def intent_for_option(option: str) -> Intent:
    """A clarification / two-reads option (llm.CLARIFY_OPTIONS) as the question the rules would have found."""
    tool, focus = CLARIFY_OPTIONS[option]
    return intent_for(Choice(intent="read_only", tool=tool, focus=focus))


def _answer_parts(hub: Hub, parts: tuple[Intent, ...]) -> str:
    """Two questions about now, from one look at the house. Two readings of the same room get one sentence when they
    arrived together, and separate sentences when one is older (answers.readings), so a fresh one never makes an old one
    look current."""
    one = {"temperature", "humidity", "air_quality", "pressure"}
    if all(p.kind == "ask_env" and p.reason in one for p in parts):
        found = hub.tools.get_environment_status()["readings"]
        return answers.readings(*(found[p.reason] for p in parts))
    return " ".join(_answer(hub, p) for p in parts)


def _danger_now(hub: Hub) -> dict | None:
    """The fire and gas status now, if it shows a danger. A history answer never hides a danger now."""
    fire = hub.tools.get_fire_and_gas_status()
    return fire if fire["status"] in ("danger", "last_known_danger") else None


async def _history_reply(hub: Hub, intent: Intent, started: float, by: str = "rules", fallback: str | None = None) -> Reply:
    """Answers about the past, two things at once, or a question back about them. The same for the rules and both
    models: only `by` differs. One `now` for the whole question, and a danger now is always said first, once."""
    now, zone, danger = hub.now(), hub.s.zone(), _danger_now(hub)
    kind = intent.kind
    if kind == "history":
        return Reply(False, answers.history_limit(intent.reason or "unknown", danger), "history", by, fallback)
    if kind == "narrow":
        text, suggestions = answers.narrow(intent.options or ())
        return Reply(False, text, "ambiguous", by, fallback, options=("narrow",), suggestions=tuple(suggestions))
    if kind == "history_clarify":
        return _period_question(intent.history, by, fallback)
    if kind == "ask_multi":
        if all(p.kind != "ask_history" for p in intent.parts):
            return Reply(True, _answer_parts(hub, intent.parts), "ask_multi", by, fallback,
                         reads=tuple(option_of(p) for p in intent.parts))
        replies = [await _one_history(hub, p.history, started, by, fallback, now, zone, None) for p in intent.parts]
        text = " ".join([answers.danger_first(danger), *(r.text for r in replies)]).strip()
        return Reply(all(r.ok for r in replies), text, "ask_multi", by, fallback)
    return await _one_history(hub, intent.history, started, by, fallback, now, zone, danger)


async def _one_history(hub: Hub, request: HistoryRequest, started: float, by: str, fallback: str | None, now: float, zone,
                       danger: dict | None) -> Reply:
    p = plan(request)
    if p.action == "limit":
        return Reply(False, answers.history_limit(p.reason, danger), "history", by, fallback, history=request)
    if p.action == "clarify":
        return _period_question(request, by, fallback)
    if window(p.request.period, now, zone) is None:
        return Reply(False, answers.history_limit("morning_not_started", danger), "history", by, fallback, history=request)
    # The app and the voice program wait 8 seconds; a model may have used up to 6 of them. Keep a little for the answer.
    seconds = min(HISTORY_QUERY_SECONDS, max(0.25, ANSWER_BY_SECONDS - (time.monotonic() - started)))
    try:
        result = await hub.history.run(p.request, now, seconds, p.defaulted)
    except HistoryUnavailable as e:
        log.warning("History could not be read: %s", e.reason)
        return Reply(False, answers.history_limit(e.reason, danger), "history", by, fallback, history=request)
    current = _current_for(hub, p.request) if p.request.compare == "now" else None
    return Reply(True, answers.history(result, now, zone, current, danger), "ask_history", by, fallback, history=request)


HISTORY_QUERY_SECONDS = 2.0
ANSWER_BY_SECONDS = 7.5


def _current_for(hub: Hub, request: HistoryRequest):
    """The reading now, from the same house tool as any other answer (with its freshness)."""
    if request.metric != "soil_moisture":
        return hub.tools.get_environment_status()["readings"][request.metric]
    plants = {p["plant"]: p for p in hub.tools.get_plant_status()["plants"]}
    return plants if request.plant == "all" else plants.get(int(request.plant))


def _period_question(request: HistoryRequest, by: str, fallback: str | None) -> Reply:
    suggestions = history_rules.suggestions(request)
    return Reply(False, answers.period_clarification(suggestions), "ambiguous", by, fallback, options=("period",),
                 suggestions=tuple(suggestions), history=request)


async def _ask_one_provider(llm: Provider, question: str) -> Outcome:
    """One provider on its own, as before the modes (tools/llm_eval.py and older tests use this)."""
    location = "cloud" if llm.location == "cloud" else "local"
    try:
        return Outcome(location, choice=await llm.choose(question))
    except LlmError as e:
        return Outcome(location, reason=e.reason)
    except Exception:  # a broken provider must never break JARVIS
        log.exception("The language model failed")
        return Outcome(location, reason="error")


async def _ask_model(hub: Hub, text: str, llm: "Intelligence | Provider", started: float, about_past: bool = False) -> Reply:
    t = _strip_fillers(normalise(text))
    # interpret() already refused these. Checked again here, because nothing like this may ever reach a model.
    if SECRET.search(t) or MODEL_SECRET_WORDS.search(t):
        return Reply(False, MODEL_SECRETS, "rejected")
    # A sentence that is not a question and has a word that changes something is an order: no model needed. A question
    # may have such a word ("why did the alarm turn on?") and goes to the model, which can only choose read-only tools.
    if not QUESTION.match(t) and (MODEL_ACTION_WORDS.search(t) or MODEL_ORDER_WORDS.search(t)):
        return Reply(False, MODEL_GUARD_ACTION, "rejected")
    question = " ".join(text.split())[:200]
    if isinstance(llm, Intelligence):
        outcome = await llm.ask(question, time.monotonic() - started)
        if outcome is None:  # the mode was changed to the rules meanwhile
            return Reply(False, UNKNOWN_TEXT, "unknown")
    else:
        outcome = await _ask_one_provider(llm, question)
    reply = await _reply_for(hub, outcome, started, about_past, question)
    reply.fallback_from = getattr(outcome, "fallback_from", "local")  # Stage 2.5: smart mode may fall back either way
    return reply


async def _reply_for(hub: Hub, outcome: Outcome, started: float | None = None, about_past: bool = False,
                     question: str | None = None) -> Reply:
    """The reply, from what the model chose. The label is the model that really chose, never the mode at the time.

    about_past: the rules saw that the question is about the past. Then a model choice of a tool for NOW is not used, so a
    question about the past is never answered with the reading now (Stage 2.3.6)."""
    if outcome.choice is None:
        text = BOTH_PROBLEM if outcome.both else problem_text(outcome.reason, outcome.location)
        return Reply(False, text, "unknown")
    by, choice = f"{outcome.location}_model", outcome.choice
    started = time.monotonic() if started is None else started
    if choice.intent == "action":
        return Reply(False, MODEL_ACTION, "rejected", by, outcome.fallback)
    if choice.intent == "unsupported":
        return Reply(False, MODEL_UNSUPPORTED, "unknown", by, outcome.fallback)
    if choice.intent == "ambiguous":  # the words are JARVIS's own, from the two checked options
        return _clarify(choice.options, by, outcome.fallback)
    if about_past and choice.intent in ("read_only", "multi_read"):
        return Reply(False, answers.history_limit("unknown", _danger_now(hub)), "history", by, outcome.fallback)
    if choice.intent == "history":  # the same planning, database work and words as for the rules
        request = history_rules.with_said_period(choice.history, question) if question else choice.history
        return await _history_reply(hub, Intent("ask_history", history=request), started, by, outcome.fallback)
    if choice.intent == "multi_read":
        parts = tuple(intent_for_option(o) for o in choice.reads)
        return await _history_reply(hub, Intent("ask_multi", parts=parts, options=choice.reads), started, by, outcome.fallback)
    intent = intent_for(choice)
    # the house is read now, after the choice
    return Reply(True, _answer(hub, intent), intent.kind, by, outcome.fallback, read=read_name(intent))


def _clarify(options: tuple[str, ...], by: str = "rules", fallback: str | None = None) -> Reply:
    text, suggestions = answers.clarification(options)
    return Reply(False, text, "ambiguous", by, fallback, options=tuple(options), suggestions=tuple(suggestions))


def read_name(intent: Intent) -> str | None:
    """The part of the house a read of now was about: an llm.CLARIFY_OPTIONS name, or "people"."""
    return "people" if intent.kind == "ask_people" else option_of(intent)


# ---------------------------------------------------------------- follow-ups (Stage 2.3.7, docs/JARVIS_MEMORY.md)
# A conversation remembers only checked, fixed values about its last question (conversation.Context). A follow-up such
# as "and yesterday?" is turned into a whole request here, by the rules, from those values and the new words: no model
# is asked and nothing remembered is ever sent to one. The new request is checked again (HistoryRequest, or a read-only
# intent), and the house is read again for it. Memory never makes anything that acts: the exact commands work as before,
# without memory, and a sentence that would act on "it" or "them" is refused.
FOLLOW_UP = re.compile(r"^(?:and|also|plus|but|then|only|just)\b|^(?:what|how) about\b|^what of\b|^(?:the )?same (?:for|with)\b")
# Words that act. With memory, a sentence that has one is never answered or carried out ("turn it off", "lock it").
ACTS = re.compile(
    r"\b(?:turn|turning|switch|switching|put|start|stop|toggle|enable|disable|activate|deactivate|arm|disarm|unlock|lock|"
    r"open|close|shut|water|silence|mute|kill|set|run|raise|lower|do it|do that)\b"
)
OPEN_DOOR = re.compile(r"\b(?:unlock|open)\b")
DO_IT = re.compile(r"^(?:just |now |then )?do (?:it|that|this|the same)\b")  # an order, though "do" starts many questions
BOTH = re.compile(r"^(?:both|both of them|(?:all|both) (?:of them|please)|either)\b")
ORDINAL = re.compile(r"\b(?:the )?(first|second|1st|2nd|former|latter)\b")
SOIL = re.compile(r"\b(?:soil|plants?|pots?|ground|earth)\b")
PEOPLE_WORDS = re.compile(r"\b(?:who|anyone|anybody|someone|somebody|people)\b")
PRESENT_VERB = re.compile(r"\b(?:is|are|am|isn't|aren't)\b|'s\b")
MEAN_ALONE = re.compile(r"\bmean\b(?! (?:by|that|it)\b)")  # "and the mean?": the average (not "what do you mean")
STOP_WORDS = frozenset(
    "the a an of for in on at about what whats how hows is was were are be been it its it's that this those these then "
    "please one ones same there any value values reading readings level levels number figure please ok okay now just "
    "and also plus but me us i you tell give show do does did with by from to over during since".split()
)
# What can be asked about the past for a part of the house read now, and what is not saved (answers.HISTORY_LIMITS).
HISTORY_OF_READ = {
    "temperature": "temperature", "humidity": "humidity", "air_quality": "air_quality", "plants": "soil_moisture",
    "alerts": "alerts", "mold": "mold_alerts", "fire_and_gas": "fire_alerts",
}
LIMIT_OF_READ = {"door": "door_lock", "security": "security", "devices": "devices", "connectivity": "connection",
                 "mqtt": "connection", "pressure": "pressure", "people": "people", **{d: "devices" for d in answers.DEVICES}}
READ_OF_METRIC = {"temperature": "temperature", "humidity": "humidity", "air_quality": "air_quality", "soil_moisture": "plants",
                  "fire_alerts": "fire_and_gas", "mold_alerts": "mold", "door_access": "door", "door_alerts": "door",
                  "plant_alerts": "plants", "alerts": "alerts", "critical_alerts": "alerts", "intrusion_alerts": "alerts"}
DEVICE_READS = frozenset(answers.DEVICES)
# Only these may come out of memory: reads, history requests, questions back, limits and refusals. Never a command.
FROM_MEMORY = frozenset({
    "ask_env", "ask_mold", "ask_plants", "ask_device", "ask_devices", "ask_door", "ask_security", "ask_safety", "ask_alerts",
    "ask_connection", "ask_status", "ask_people", "ask_history", "ask_multi", "history", "context_missing", "rejected",
    "door_unlock", "history_clarify",
})
# These are never changed by memory: commands go their exact way, and every refusal stays a refusal.
NOT_FOLLOW_UPS = frozenset({"actuator", "actuator_toggle", "water", "door_lock", "armed", "silence", "rejected", "door_unlock", "propose",
                            "disarm", "empty", "help", "ask_ai", "unsupported", "chat"})


@dataclass(frozen=True)
class Slots:
    """What a follow-up says, from the same word patterns as whole questions. None: not said."""

    period: str | None = None  # a supported period
    other_period: bool = False  # a period JARVIS does not support ("last week")
    future: bool = False
    earlier: bool = False  # "the day before", "before that"
    earlier_unit: str | None = None  # the length it names ("day", "week", "6 hours"), which must fit the last period
    day_before_yesterday: bool = False
    alert_kind: str | None = None  # "critical", "fire" without the word "alert": only used after a question about alerts
    statistic: str | None = None
    metric: str | None = None  # a saved history metric
    limit: str | None = None  # something that is not saved (answers.HISTORY_LIMITS)
    plant: str | None = None
    read: str | None = None  # a part of the house now (llm.CLARIFY_OPTIONS name, or "people")
    devices: frozenset = frozenset()
    now: bool = False

    @property
    def about_past(self) -> bool:
        return bool(self.period or self.other_period or self.future or self.earlier or self.statistic)

    @property
    def any(self) -> bool:
        return self.about_past or bool(self.metric or self.limit or self.plant or self.read or self.devices or self.now
                                       or self.alert_kind)


def _slots(t: str) -> Slots:
    before_yesterday = bool(DAY_BEFORE_YESTERDAY.search(t))
    when = DAY_BEFORE_YESTERDAY.sub(" ", t)  # only after "yesterday" (_from_history), as the day before it
    found = [name for name, pattern in history_rules.PERIODS if pattern.search(when)]
    other = bool(history_rules.UNSUPPORTED_PERIOD.search(when)) and not (found and history_rules.PREVIOUS.search(when))
    if not found and not other:
        found = [name for name, pattern in BARE_PERIODS if pattern.search(when)]  # "and 12 hours?"
    unit = EARLIER_UNIT.search(t)
    statistic = history_rules._statistic(t)
    if statistic is None and MEAN_ALONE.search(t):
        statistic = "average"
    metric = history_rules._event_metric(t)
    if metric is None:
        sensors = history_rules._sensor_metrics(t)
        metric = sensors[0] if len(sensors) == 1 and sensors != ["?water"] else None
    limit = None
    if metric is None:
        limit = history_rules._unrecorded(t) or ("people" if PEOPLE_WORDS.search(t) else None)
    plant = history_rules._plant(t)
    devices = frozenset(ASKED_DEVICES[n] for n in ASKED_DEVICE.findall(t))
    read = None
    question = _find_device_question(t) or _find_topic(t, question=True)
    if not question.weak and question.kind not in ("unknown", "ambiguous"):
        read = read_name(question)
    if read is None and len(devices) == 1:
        read = next(iter(devices))
    if read is None and AIR.search(t):
        read = "humidity"
    return Slots(
        period=None if other else (found[0] if found else None), other_period=other,
        future=bool(history_rules.FUTURE.search(t)), earlier=bool(history_rules.PREVIOUS.search(t)) or before_yesterday,
        earlier_unit=_unit(unit) if unit else None, alert_kind=next((n for n, p in history_rules.ALERT_KINDS if p.search(t)), None),
        day_before_yesterday=before_yesterday, statistic=statistic,
        metric=metric, limit=limit, plant=plant, read=read, devices=devices, now=bool(history_rules.NOW.search(t)),
    )


DAY_BEFORE_YESTERDAY = re.compile(r"\bday before yesterday\b")
# A length on its own, in a follow-up only ("and 12 hours?"): the rolling period of that length.
BARE_PERIODS = (
    ("last_6_hours", re.compile(r"\b(?:6|six) hours\b")), ("last_12_hours", re.compile(r"\b(?:12|twelve) hours\b")),
    ("last_24_hours", re.compile(r"\b(?:24|twenty[- ]?four) hours\b")), ("last_3_days", re.compile(r"\b(?:3|three) days\b")),
    ("last_7_days", re.compile(r"\b(?:7|seven) days\b")),
)
EARLIER_UNIT = re.compile(
    r"\b(hour|6 hours|six hours|12 hours|twelve hours|24 hours|3 days|three days|7 days|seven days|day|week) before\b|"
    r"\bprevious (hour|6 hours|12 hours|24 hours|3 days|7 days|day|week)\b|\b(week)'s\b"
)
UNIT_NAMES = {"six hours": "6 hours", "twelve hours": "12 hours", "three days": "3 days", "seven days": "7 days"}
# The period before which a named length makes sense: "the week before" only after the last 7 days.
UNIT_FITS = {"hour": {"last_hour"}, "6 hours": {"last_6_hours"}, "12 hours": {"last_12_hours"}, "24 hours": {"last_24_hours"},
             "3 days": {"last_3_days"}, "7 days": {"last_7_days"}, "week": {"last_7_days"},
             "day": {"today", "yesterday", "last_24_hours"}}
def _unit(found: re.Match) -> str:
    name = next(g for g in found.groups() if g)
    return UNIT_NAMES.get(name, name)


FRAGMENT_WORDS = (  # the plant number first: "plant" alone is also a sensor word
    history_rules.PLANT, *(p for _, p in history_rules.PERIODS), history_rules.UNSUPPORTED_PERIOD, history_rules.FUTURE, history_rules.PREVIOUS,
    history_rules.NOW, *(p for _, p in history_rules.STATISTICS), MEAN_ALONE, *(p for _, p in history_rules.SENSOR_WORDS),
    history_rules.ALERT_WORD, *(p for _, p in history_rules.ALERT_KINDS), history_rules.DOOR, history_rules.ACCESS,
    history_rules.PLANT, history_rules.EVERY_PLANT, *(p for _, p in history_rules.UNRECORDED_READING), history_rules.DEVICE_HISTORY,
    history_rules.SECURITY_HISTORY, history_rules.CONNECTION_HISTORY, ASKED_DEVICE, *(p for _, p in SUBJECTS), AIR, MOISTURE,
    *(p for _, p in BARE_PERIODS), EARLIER_UNIT, DAY_BEFORE_YESTERDAY, re.compile(r"\bones?\b"),
    SOIL, BOTH, ORDINAL, PEOPLE_WORDS, re.compile(r"\b(?:in total|total|overall|altogether|instead)\b"),
)


def _fragment(t: str) -> bool:
    """Only the words of a follow-up ("yesterday?", "the highest", "plant 2", "and the fan"), nothing else."""
    rest = FOLLOW_UP.sub(" ", t)
    for pattern in FRAGMENT_WORDS:
        rest = pattern.sub(" ", rest)
    return not [w for w in re.findall(r"[a-z0-9']+", rest) if w not in STOP_WORDS]


def needs_memory(t: str) -> bool:
    """Only the words that change, and nothing that says what it is about ("and yesterday?", "what was the highest?").
    Without memory (an older app, or nothing remembered) no model is asked: it could only guess the subject."""
    if not (FOLLOW_UP.match(t) or _fragment(t)):
        return False
    s = _slots(t)
    return not (s.metric or s.limit or s.read or s.devices or s.alert_kind or s.plant)


def intent_for_read(read: str, t: str = "") -> Intent:
    if read == "people":
        return Intent("ask_people")
    intent = intent_for_option(read)
    if intent.kind == "ask_device" and re.search(r"\b(?:working|spinning)\b", t):
        intent = replace(intent, reason="working")
    return intent


def follow_up(t: str, intent: Intent, ctx: Context, renewed: bool = False) -> Intent | None:
    """The question, understood with the conversation's memory, or None: answer `intent` as without memory.

    t: normalised, without fillers. intent: what interpret() found for the same words (all its guards already ran)."""
    if intent.kind == "rejected" and intent.reason == "action" and PRONOUN.search(t) and not ctx.empty:
        return _context_refusal(t, ctx)  # still a refusal, but it says which exact command to use instead
    if intent.kind in NOT_FOLLOW_UPS:
        return None  # an exact command, or a refusal: never changed by memory
    command_words = intent.kind == "clarify"  # "the fan": an incomplete command, so it asks "on or off?"
    guarded = _guard(t)  # the original words are checked again, also those that looked like a command
    if guarded:
        return guarded
    fragment = _fragment(t)
    acting = ACTS.search(t) or (not fragment and (MODEL_ACTION_WORDS.search(t) or MODEL_ORDER_WORDS.search(t)))
    if (not QUESTION.match(t) or DO_IT.match(t)) and acting:  # "turn it off", "and make the fan faster"
        if command_words:
            return None  # "turn the fan": the question "on or off?" as before
        return _context_refusal(t, ctx)
    if command_words and not (ctx.options or ctx.read in DEVICE_READS or ctx.read == "devices"):
        return None  # "the fan" on its own, with nothing about devices before it: "on or off?" as before
    s = _slots(t)
    if ctx.options or ctx.period_for:
        answer = _answer_pending(t, s, ctx)
        if answer is not None:
            return answer
    if intent.kind == "ambiguous" and intent.options != ("device",):
        return None  # "is it damp?": a new question back, about something new
    # A follow-up: "and ...", "what about ...", or only the words that change ("yesterday?", "plant 2", "the highest").
    # A whole short question ("is security armed?") is not one.
    form = bool(FOLLOW_UP.match(t)) or (fragment and not QUESTION.match(t))
    unanswerable = intent.kind == "unknown" or (intent.kind == "history" and intent.weak)  # "what was the highest?"
    if intent.kind == "ambiguous" and ctx.read in DEVICE_READS and PRONOUN.search(t) and not s.about_past:
        return intent_for_read(ctx.read, t)  # "is it working?" after "is the fan on?"
    if ctx.history or ctx.read:
        unclear = (intent.weak or intent.kind in ("unknown", "history_clarify", "clarify")
                   or (intent.kind == "ambiguous" and ctx.read in DEVICE_READS)
                   or (ctx.history is not None and s.statistic and not s.period and not s.now and not PRESENT_VERB.search(t)
                       and intent.kind != "ask_history"))  # "how many alerts in total?" after one about yesterday
        # Only a question or a fragment is completed with memory. A statement ("I'd love the fan going faster") is a wish,
        # not a question: it goes the old way (a model, which can only refuse to act, or "not understood").
        if not (form or (unclear and s.any and (QUESTION.match(t) or fragment))):
            return None  # a whole new question, or not a question: answered as it is
        resolved = None
        if s.any:  # "what about it?" says nothing new: never a repeat of the last answer as a guess
            resolved = _from_history(t, s, ctx.history) if ctx.history else _from_read(t, s, intent, ctx.read)
        if resolved is not None or form or (fragment and unanswerable):
            return resolved or Intent("context_missing", reason="unclear")
        return None
    if not (form or (fragment and unanswerable)):
        return None  # nothing remembered, and a whole question: as without memory
    if s.read and not s.about_past and (unanswerable or intent.kind in ("clarify", "ambiguous")):
        return intent_for_read(s.read, t)  # "what about the heater?": it names the thing, so no memory is needed
    if unanswerable or intent.kind == "ambiguous":
        return Intent("context_missing", reason="forgotten" if renewed else "unclear")
    return None  # "and the humidity?", "and the air pressure yesterday?": whole enough, answered as it is


def _context_refusal(t: str, ctx: Context) -> Intent:
    """A sentence that would act on what was talked about: always refused. The words say what to say instead."""
    if ctx.empty:
        return Intent("rejected", reason=_why_rejected(t))  # nothing was talked about: the refusals as before
    if OPEN_DOOR.search(t) and (ctx.read == "door" or (ctx.history and ctx.history.metric in ("door_access", "door_alerts"))):
        return Intent("door_unlock")
    device = ctx.read if ctx.read in DEVICE_READS else None
    on = True if ON.search(t) and not OFF.search(t) else False if OFF.search(t) and not ON.search(t) else None
    return Intent("rejected", reason="context_action", device=device, on=on)


def _answer_pending(t: str, s: Slots, ctx: Context) -> Intent | None:
    """A short answer to the question back that is still open ("the soil", "yesterday", "the fan")."""
    if ctx.period_for is not None:
        if s.metric and s.metric != ctx.period_for.metric or (s.read and HISTORY_OF_READ.get(s.read) != ctx.period_for.metric):
            return None  # another question
        if s.future:
            return Intent("history", reason="future")
        if s.other_period:
            return Intent("history", reason="period")
        if s.period:
            values = {**ctx.period_for.fields(), "period": s.period, **({"statistic": s.statistic} if s.statistic else {})}
            request = make_request(**values) or make_request(**{**values, "compare": "none"})
            return Intent("ask_history", history=request) if request else None
        if s.statistic and _fragment(t):  # "and the lowest?": the same question back, about the lowest
            request = make_request(**{**ctx.period_for.fields(), "statistic": s.statistic})
            return Intent("history_clarify", history=request) if request else None
        return None
    if s.about_past:
        return None  # a question about the past is not an answer to "which of the two?"
    if ctx.options == ("device",):
        return Intent("ask_device", device=next(iter(s.devices))) if len(s.devices) == 1 else None
    options = ctx.options
    if BOTH.match(t):
        return Intent("ask_multi", parts=tuple(intent_for_option(o) for o in options), options=options)
    which = ORDINAL.search(t)
    if which and _fragment(t):
        return intent_for_option(options[0 if which.group(1) in ("first", "1st", "former") else 1])
    chosen = {o for o in options if o == s.read or (o in s.devices)}
    if "plants" in options and SOIL.search(t):
        chosen.add("plants")
    if "humidity" in options and AIR.search(t):
        chosen.add("humidity")
    return intent_for_read(chosen.pop(), t) if len(chosen) == 1 else None


def _from_history(t: str, s: Slots, last: HistoryRequest) -> Intent | None:
    """A follow-up to a question about the past: what it says, and the rest from the last request."""
    if s.future:
        return Intent("history", reason="future")
    if s.other_period:
        return Intent("history", reason="period")
    if s.now and not s.period:  # "what about right now?": the reading now, read again
        read = s.read or READ_OF_METRIC.get(s.metric or last.metric)
        return intent_for_read(read, t) if read else None
    metric = s.metric
    if metric is None and last.metric in ALERT_METRICS:  # "and critical ones?" after a question about alerts
        metric = s.alert_kind
    if metric is None and s.limit:  # "and the gas level?": not saved (before the fire alerts that a gas danger raises)
        return Intent("history", reason=s.limit)
    if metric is None and s.read:
        if s.read in LIMIT_OF_READ and s.read != "door":
            return Intent("history", reason=LIMIT_OF_READ[s.read])
        metric = "door_access" if s.read == "door" else HISTORY_OF_READ.get(s.read)
    if metric is None and s.plant is not None:
        metric = "soil_moisture"
    metric = metric or last.metric
    if s.plant is not None and int(s.plant) > history_rules.MAX_PLANT:
        return Intent("history", reason="plant_range")
    plant = "all"
    if metric == "soil_moisture":
        plant = s.plant or (last.plant if last.metric == "soil_moisture" else "all")
    statistic = s.statistic or last.statistic
    if metric in EVENT_METRICS and statistic not in EVENT_STATISTICS:
        statistic = "summary"  # "the average temperature yesterday" -> "and the alerts?": what happened yesterday
    elif metric in SENSOR_METRICS and last.metric in EVENT_METRICS and not s.statistic and statistic == "count":
        statistic = "summary"  # "how many alerts yesterday?" -> "and the humidity?": not a count of readings
    compare = last.compare
    if s.earlier and not s.period:  # "and the day before?": this period, and the one before it
        if (s.day_before_yesterday and last.period != "yesterday") or (s.earlier_unit and last.period not in UNIT_FITS[s.earlier_unit]):
            return Intent("history", reason="period")  # "the week before" after "yesterday": not a period JARVIS has
        compare = "previous_period"
    elif s.day_before_yesterday:
        return Intent("history", reason="period")
    values = {"metric": metric, "period": s.period or last.period, "statistic": statistic, "plant": plant, "compare": compare}
    request = make_request(**values) or make_request(**{**values, "compare": "none"})
    return Intent("ask_history", history=request) if request else None


def _from_read(t: str, s: Slots, intent: Intent, last: str) -> Intent | None:
    """A follow-up to a question about now: another part of the house now, or the same one in the past."""
    if s.about_past:
        if s.future:
            return Intent("history", reason="future")
        if s.other_period:
            return Intent("history", reason="period")
        metric, limit = s.metric, s.limit if not s.metric else None
        if metric is None and limit is None:
            about = s.read if s.read in HISTORY_OF_READ or s.read in LIMIT_OF_READ else last  # "in the bathroom": the last
            metric, limit = HISTORY_OF_READ.get(about), LIMIT_OF_READ.get(about)
        if limit:
            return Intent("history", reason=limit)
        if metric is None:
            return None
        if s.plant is not None and int(s.plant) > history_rules.MAX_PLANT:
            return Intent("history", reason="plant_range")
        plant = s.plant if metric == "soil_moisture" and s.plant is not None else "all"
        statistic, compare = s.statistic or "summary", "none"
        if metric in EVENT_METRICS and statistic not in EVENT_STATISTICS:
            statistic = "summary"
        if metric in SENSOR_METRICS and s.period and history_rules.COMPARATIVE.search(t):
            # "how does that compare with yesterday?" after the reading now: that period against the reading now
            compare, statistic = "now", statistic if statistic in COMPARE_NOW else "average"
        request = make_request(metric=metric, period=s.period or "unspecified", statistic=statistic, plant=plant, compare=compare)
        return Intent("ask_history", history=request) if request else None
    if s.read:
        return intent_for_read(s.read, t)
    if s.now or (s.plant is not None and last == "plants"):
        return intent_for_read(last, t)  # read again, now
    if last in DEVICE_READS and PRONOUN.search(t) and intent.kind == "ambiguous":
        return intent_for_read(last, t)  # "is it working?" after "is the fan on?"
    return None


def next_context(ctx: Context, reply: Reply, resolved: Intent | None) -> Context:
    """What the conversation remembers after this reply. Only a successful answer becomes the new "last question"; a
    question back is remembered until it is answered or replaced; anything else keeps the last answered question."""
    if reply.intent == "ambiguous":
        if reply.options == ("period",) and reply.history is not None and reply.history.period == "unspecified":
            return Context(period_for=reply.history)
        if reply.options == ("device",) or (reply.options and len(reply.options) == 2):
            return Context(options=reply.options)
        return EMPTY  # "fewer things at once"
    if reply.ok and reply.intent == "ask_history" and reply.history is not None:
        return Context(history=reply.history)
    if reply.ok and reply.read is not None:
        return Context(read=reply.read)
    if reply.ok and reply.intent == "ask_multi":
        return EMPTY  # two things: a short follow-up could mean either, so it is asked again in full
    if ctx.period_for is not None and resolved is not None and resolved.kind == "history" and resolved.reason == "period":
        return ctx  # "last week" to "which period?": the question back stays open
    return Context(read=ctx.read, history=ctx.history)


def _with_hint(reply: Reply) -> Reply:
    if reply.intent == "ambiguous" and reply.options:
        key = "period" if reply.options == ("period",) else "device" if reply.options == ("device",) else \
            "options" if len(reply.options) == 2 else None
        if key:
            reply.text += answers.SHORT_ANSWER_HINT[key]
    return reply


async def run(hub: Hub, text: str, llm: "Intelligence | Provider | None" = None, memory: Memory | None = None,
              spoken: bool = False) -> Reply:
    """One question or command. With `memory` (Stage 2.3.7), a follow-up is understood with the conversation's last
    question, and the conversation then remembers this one. Without it, every question is on its own, as before."""
    if memory is None:
        return await _run(hub, text, llm, interpret(text, spoken=True) if spoken else interpret(text), time.monotonic())
    started = time.monotonic()
    turn, ctx = memory.begin()
    t = _strip_fillers(normalise(text))
    if ctx.proposal is not None or YES.match(t) or NO.match(t):
        answer = await _answer_proposal(hub, text, llm, t, ctx, memory, turn, started)
        if answer is not None:
            return answer
    intent = interpret(text, spoken=True) if spoken else interpret(text)
    if intent.kind == "propose":  # "I want the fan on": asked back; only "yes" in this conversation carries it out
        memory.keep(turn, Context(read=ctx.read, history=ctx.history, proposal=(intent.reason, intent.device, intent.on),
                                  proposed_at=memory.clock()))
        return Reply(False, answers.proposal_question(*_proposal_words(intent), PROPOSAL_SECONDS), "propose")
    resolved = follow_up(_strip_fillers(normalise(text)), intent, ctx, memory.renewed)
    if resolved is not None and resolved.kind not in FROM_MEMORY:
        resolved = Intent("context_missing", reason="unclear")  # cannot happen: memory never makes anything else
    reply = await _run(hub, text, llm, resolved or intent, started)
    reply.followup = resolved is not None and reply.ok
    memory.keep(turn, next_context(ctx, reply, resolved))
    return _with_hint(reply)


YES = re.compile(r"^(?:yes|yeah|yep|yup|sure|ok|okay|confirm|confirmed|go ahead|yes,? (?:please|do it|go ahead|confirm))[.!]*$")
NO = re.compile(r"^(?:no|nope|cancel|stop|don't|do not|no,? (?:thanks|thank you|cancel|don't)|never mind|forget it)[.!]*$")


def _proposal_words(p: Intent) -> tuple[str, str, str]:
    """(why it is asked, what JARVIS would do, the exact command that does it without asking)."""
    misheard = p.options == ("misheard",)
    why = "I am not sure I heard that right. " if misheard else ""
    if p.reason == "water":
        if not misheard:
            why = f"There is one pump for all the plants, so I cannot water only plant {p.options[0]}. "
        return (why, f"water all the plants for {WATER_SECONDS} seconds", "water the plants")
    if p.reason == "door_lock":
        return (why, "lock the front door", "lock the door")
    action = f"turn {'on' if p.on else 'off'} the {NICE[p.device]}"
    return (why, action, action)


async def _answer_proposal(hub: Hub, text: str, llm, t: str, ctx: Context, memory: Memory, turn: int, started: float) -> Reply | None:
    """Stage 2.3.8: "yes" or "no" to a proposed command. The proposal is removed BEFORE anything is done, so it can be
    used once only; anything else than yes or no also removes it (None: answer the message as usual)."""
    plain = Context(read=ctx.read, history=ctx.history)
    if ctx.proposal is None:
        memory.keep(turn, plain)
        return Reply(False, answers.NOTHING_TO_CONFIRM, "propose")
    memory.keep(turn, plain)
    if NO.match(t):
        return Reply(False, answers.PROPOSAL_CANCELLED, "propose")
    if not YES.match(t):
        return None
    if memory.clock() - ctx.proposed_at > PROPOSAL_SECONDS:
        return Reply(False, answers.PROPOSAL_EXPIRED, "propose")
    kind, device, on = ctx.proposal
    command = proposed_command(Intent("propose", device=device, on=on, reason=kind))
    if command.kind not in PROPOSABLE:  # cannot happen: only these can be proposed (conversation.Context checks it too)
        return Reply(False, answers.NOTHING_TO_CONFIRM, "propose")
    return await _run(hub, text, llm, command, started)  # the same command path and every safety check, now


async def _run(hub: Hub, text: str, llm: "Intelligence | Provider | None", intent: Intent, started: float) -> Reply:
    # started: the shared deadline for all model work on this question starts there
    if intent.kind == "context_missing":
        return Reply(False, answers.CONTEXT_MISSING[intent.reason or "unclear"], "context_missing")
    if intent.kind == "propose":  # no conversation, so nothing can be confirmed: the exact words to say instead
        why, _, exact = _proposal_words(intent)
        return Reply(False, f'{why}I have not done anything. To do it, say "{exact}".', "propose")
    if intent.kind == "rejected" and intent.reason == "context_action":
        return Reply(False, answers.context_action(intent.device, intent.on), "rejected")
    model = llm is not None and getattr(llm, "uses_model", True)
    if model and (intent.kind == "unknown" or intent.weak) and needs_memory(_strip_fillers(normalise(text))):
        model = False  # "and yesterday?" on its own: a model could only guess what it is about, so the rules answer
    if (intent.kind == "unknown" or intent.weak) and model:
        return await _ask_model(hub, text, llm, started, about_past=intent.kind == "history")
    if intent.kind == "history" and intent.weak:  # about the past, no model: what JARVIS can answer, never a guess
        return await _history_reply(hub, intent, started)
    if intent.weak or intent.kind == "ambiguous":  # no model: a keyword guess is never given as an answer
        return _clarify(intent.options)
    if intent.kind in ("ask_history", "history_clarify", "narrow", "history") or (intent.kind == "ask_multi"):
        return await _history_reply(hub, intent, started)
    kind = intent.kind
    answer = _answer(hub, intent)
    if answer is not None:
        return Reply(True, answer, kind, read=read_name(intent))
    try:
        if kind == "empty":
            return Reply(False, "I did not hear anything.", kind)
        if kind == "help":
            return Reply(True, HELP_TEXT, kind)
        if kind == "chat":
            return Reply(True, answers.small_talk(intent.reason, hub.now(), hub.s.zone()), kind)
        if kind == "unsupported":  # the same words as when a model says so
            return Reply(False, MODEL_UNSUPPORTED, "unknown")
        if kind == "ask_ai":
            return Reply(True, AI_TEXT, kind)
        if kind == "unknown":
            return Reply(False, UNKNOWN_TEXT, kind)
        if kind == "rejected":
            return Reply(False, REJECTED[intent.reason], kind)
        if kind == "history":
            return Reply(False, HISTORY_TEXT, kind)
        if kind == "clarify":
            device = NICE[intent.device]
            return Reply(False, f'Do you want the {device} on or off? Please say the whole command, such as "turn on the {device}".', kind)
        if kind == "door_unlock":
            return Reply(False, "I cannot unlock the door by voice or text, so I have not done anything. Use the app, the fingerprint sensor, the keypad or your face.", kind)
        if kind == "disarm":
            return Reply(False, "I cannot turn security off by voice or text, so I have not done anything. Use the Security screen in the app.", kind)
        if kind == "door_lock":
            hub.set_door(DoorCommand(action="lock", source="voice"))
            return await _confirmed(hub, "door", "locked", "lock the door", "The door is locked.", kind)
        if kind == "armed":
            # Always True: Jarvis can turn security on, but never off.
            if await hub.set_armed(True):
                return Reply(True, "Security is armed on the server. I sent this to the boards, but they do not confirm it.", kind)
            return Reply(False, "Security is armed on the server, but I could not reach the house. Camera and sensor warnings may not arrive.", kind)
        if kind == "water":
            hub.set_actuator("pump", ActuatorCommand(action="on", seconds=WATER_SECONDS))
            return await _confirmed(hub, "pump", "on", f"run the pump for {WATER_SECONDS} seconds",
                                    f"The pump is running for {WATER_SECONDS} seconds.", kind)
        if kind == "silence":
            # Jarvis cannot tell who is speaking, so the Hub refuses this unless it is safe (see alarm.py).
            hub.set_actuator("buzzer", ActuatorCommand(action="off"))
            return await _confirmed(hub, "buzzer", "off", "silence the alarm", "The alarm sound is off.", kind)
        if kind in ("actuator", "actuator_toggle"):
            device = NICE[intent.device]
            # The Hub decides what toggle means, so JARVIS and the app cannot disagree (see Hub._opposite).
            action = "toggle" if kind == "actuator_toggle" else "on" if intent.on else "off"
            sent = hub.set_actuator(intent.device, ActuatorCommand(action=action))
            return await _confirmed(hub, intent.device, sent["action"], f"turn {sent['action']} the {device}",
                                    f"The {device} is now {sent['action']}.", kind)
    except SilenceRefused as e:
        return Reply(False, f"I have not done anything. {e}", kind)
    except ToggleRefused as e:
        device = NICE[e.device]
        return Reply(
            False,
            f"I cannot toggle the {device} because its current state is not confirmed: {e.reason}. "
            f'I have not done anything. Say "turn on the {device}" or "turn off the {device}" instead.',
            kind,
        )
    except CommandRefused as e:
        return Reply(False, str(e), kind)
    except CommandFailed:
        return Reply(False, "I could not reach the house. Is the message broker running?", kind)
    return Reply(False, "Sorry, I did not understand that.", "unknown")
