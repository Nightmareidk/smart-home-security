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

A language model (llm.py) is only asked about a sentence that the rules here did not understand at all, and only to
choose a read-only tool. It never sees a command: every command, and every question the rules know, is handled exactly
as before. Whatever it chooses, the answer is written by the same code as for the rules, so the local and the cloud AI
give the same words for the same choice: only the note about who understood the question differs.

Which model is asked depends on the intelligence mode (intelligence.py): local, cloud, automatic (local first) or rules.
"""
import logging
import re
import time
from dataclasses import dataclass

from . import jarvis_answers as answers
from .hub import CommandFailed, CommandRefused, Hub, SilenceRefused, ToggleRefused
from .intelligence import Intelligence, Outcome
from .llm import Choice, LlmError, Provider
from .models import ActuatorCommand, DoorCommand

log = logging.getLogger("home.jarvis")

WATER_SECONDS = 10

HELP_TEXT = (
    "I can switch the light, grow light, fan, humidifier and heater, water the plants, lock the door, "
    "arm the security, silence the alarm, and tell you the temperature, humidity, air quality, mold risk, plants, "
    "devices, door, security, fire and gas sensors, connections, who is home and any alerts. "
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


@dataclass
class Reply:
    ok: bool
    text: str
    intent: str
    understood_by: str = "rules"  # or "local_model" or "cloud_model": that language model chose the tool
    fallback: str | None = None  # automatic mode: why the local AI did not answer before the cloud did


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
    r"\b(?:on|off|running|working|spinning)(?: now| right now| currently| at the moment| today| in the \w+)*[?.!]*$"
)
# These can also be asked about. They are not in DEVICE_NAMES, because everything in there can be switched.
ASKED_DEVICES = {
    **DEVICE_NAMES, "fans": "fan", "heaters": "heater", "humidifiers": "humidifier", "grow lights": "growlight",
    "pump": "pump", "water pump": "pump", "buzzer": "buzzer", "siren": "buzzer",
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
ENVIRONMENT = {
    "temperature": re.compile(r"\b(?:temperature|temp|warm|hot|cold|degrees)\b"),
    "humidity": re.compile(r"\b(?:humidity|humid)\b"),
    "air_quality": re.compile(r"\bair quality\b"),
    "pressure": re.compile(r"\bpressure\b"),
}
OUTSIDE = re.compile(r"\b(?:outside|outdoors?|weather)\b")  # there is no sensor there

# What a question is about. The first match wins.
QUESTION_TOPICS = (
    ("ask_connection", CONNECTION),
    ("ask_safety", DANGER),
    ("ask_mold", re.compile(r"\bmou?ld\b")),
    ("ask_env", re.compile(r"\b(?:temperature|temp|humidity|humid|warm|hot|cold|climate|degrees|air quality|pressure)\b")),
    ("ask_plants", re.compile(r"\b(?:plants?|soil|moisture|thirsty)\b")),
    ("ask_status", re.compile(r"\b(?:everything|all)\b.*\b(?:ok|okay|fine|good|alright|well)\b")),
    ("ask_security", re.compile(r"\b(?:dis)?armed\b")),
    ("ask_door", re.compile(r"\bdoor\b|\blocked\b")),
    ("ask_people", re.compile(r"\bwho\b|\banyone\b|\bhome\b")),
    ("ask_alerts", re.compile(r"\b(?:alerts?|warnings?|notifications?)\b")),
    ("ask_security", SECURITY),
    ("ask_env", re.compile(r"\b(?:environment|conditions|bathroom|room)\b")),
    ("ask_status", re.compile(r"\bstatus\b|\bhouse\b")),
)
# The same for words that are not a question, such as "temperature" or "status".
OTHER_TOPICS = (
    ("ask_connection", re.compile(r"\b(?:mqtt|broker|connection|connections|connectivity|online|offline)\b")),
    ("ask_safety", DANGER),
    ("ask_mold", re.compile(r"\bmou?ld\b")),
    ("ask_env", re.compile(r"\b(?:temperature|humidity|climate|air quality|air pressure)\b")),
    ("ask_plants", re.compile(r"\b(?:plants?|soil)\b")),
    ("ask_door", re.compile(r"\bdoor\b")),
    ("ask_people", re.compile(r"\bwho\b.*\b(?:home|here)\b|\banyone\b")),
    ("ask_alerts", re.compile(r"\balerts?\b")),
    ("ask_security", SECURITY),
    ("ask_status", re.compile(r"\bstatus\b")),
)

# Every one of these must say that nothing was done.
REJECTED = {
    "negative": "I heard a word such as no, not or never, so I have not done anything.",
    "not_now": "I can only do things straight away, not later or only in some cases. I have not done anything.",
    "several": "Please give me one command at a time. I have not done anything.",
    "water": f'I cannot choose a plant or a time. I have not done anything. Say "water the plants" to run the pump for {WATER_SECONDS} seconds.',
    "silence": 'I have not done anything. To stop the alarm, say "silence the alarm".',
    "question": "I can tell you how things are now, but I cannot explain or give advice. I have not done anything.",
    "unclear": 'I have not done anything. Please give me one clear command, such as "turn on the fan".',
}
HISTORY_TEXT = (
    "I only know the latest readings, so I cannot answer questions about other times, averages or changes yet. "
    "The Analytics screen in the app shows past sensor readings."
)


def interpret(text: str) -> Intent:
    t = normalise(text)
    if not re.search(r"\w", t):
        return Intent("empty")
    command = find_command(t)
    if command:
        return command

    # It is not a command, so from here on Jarvis can only answer, ask or refuse.
    t = re.sub(f"^{POLITE_START}", "", t)
    if re.search(r"\bhelp\b|what can you do", t) and not DANGER.search(t):  # "help, there is a fire" is not a question about commands
        return Intent("help")
    if QUESTION.match(t):
        return _interpret_question(t)
    if UNLOCK.search(t):
        return Intent("door_unlock")
    if DISARM.search(t) or (SECURITY.search(t) and OFF.search(t)):
        return Intent("disarm")
    if _mentions_control(t):
        return Intent("rejected", reason=_why_rejected(t))
    if _is_about_another_time(t):
        return Intent("history")
    if DEVICE_STATE.search(t):  # "fan status"
        device = _find_device_question(t)
        if device:
            return device
    return _find_topic(t, OTHER_TOPICS)


def _interpret_question(t: str) -> Intent:
    if LAST_REPORT.search(t) and not OTHER_TIME.search(t):  # "when did the sensors last report" is about now
        return Intent("ask_connection", reason="when")
    if _is_about_another_time(t):
        return Intent("history")
    if CONTROL_IN_QUESTION.search(t) and _mentions_control(t):  # "is it safe to turn on the heater"
        return Intent("rejected", reason="question")
    if NO_DATA.search(t):
        return Intent("ask_connection", reason="why")
    if ADVICE.search(t) and not DANGER.search(t) and (SUBJECT.search(t) or _mentions_control(t)):
        return Intent("rejected", reason="question")
    return _find_device_question(t) or _find_topic(t, QUESTION_TOPICS)


def _find_device_question(t: str) -> Intent | None:
    devices = {ASKED_DEVICES[name] for name in ASKED_DEVICE.findall(t)}
    if not (STATE_QUESTION.search(t) or (devices and DEVICE_STATE.search(t))):
        return None
    if len(devices) == 1:
        return Intent("ask_device", device=devices.pop(), reason="working" if re.search(r"\b(?:working|spinning)\b", t) else None)
    if devices or ALL_DEVICES.search(t):
        return Intent("ask_devices", reason=" ".join(sorted(devices)))
    return None


def _find_topic(t: str, topics: tuple) -> Intent:
    for kind, pattern in topics:
        if pattern.search(t):
            if kind == "ask_env" and OUTSIDE.search(t):
                return Intent("unknown")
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
    return Reply(True, f"I sent the command to {what}. It is not confirmed yet.", kind)


def _answer(hub: Hub, intent: Intent) -> str | None:
    """The answer to a question, or None if the intent is not a question. It only reads."""
    tools, about = hub.tools, intent.reason
    match intent.kind:
        case "ask_env":
            return answers.environment(tools.get_environment_status(), about)
        case "ask_mold":
            return answers.mold(tools.get_environment_status(), tools.get_open_alerts())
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
            return Intent("ask_status")
    raise ValueError(f"No answer for {choice.tool}")  # cannot happen: Choice only allows the tools above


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


async def _ask_model(hub: Hub, text: str, llm: "Intelligence | Provider", started: float) -> Reply:
    t = re.sub(f"^{POLITE_START}", "", normalise(text))
    if MODEL_SECRET_WORDS.search(t):
        return Reply(False, MODEL_SECRETS, "rejected")
    if MODEL_ACTION_WORDS.search(t) or (not QUESTION.match(t) and MODEL_ORDER_WORDS.search(t)):
        return Reply(False, MODEL_GUARD_ACTION, "rejected")
    question = " ".join(text.split())[:200]
    if isinstance(llm, Intelligence):
        outcome = await llm.ask(question, time.monotonic() - started)
        if outcome is None:  # the mode was changed to the rules meanwhile
            return Reply(False, UNKNOWN_TEXT, "unknown")
    else:
        outcome = await _ask_one_provider(llm, question)
    return _reply_for(hub, outcome)


def _reply_for(hub: Hub, outcome: Outcome) -> Reply:
    """The reply, from what the model chose. The label is the model that really chose, never the mode at the time."""
    if outcome.choice is None:
        text = BOTH_PROBLEM if outcome.both else problem_text(outcome.reason, outcome.location)
        return Reply(False, text, "unknown")
    by, choice = f"{outcome.location}_model", outcome.choice
    if choice.intent == "action":
        return Reply(False, MODEL_ACTION, "rejected", by, outcome.fallback)
    if choice.intent == "unsupported":
        return Reply(False, MODEL_UNSUPPORTED, "unknown", by, outcome.fallback)
    intent = intent_for(choice)
    return Reply(True, _answer(hub, intent), intent.kind, by, outcome.fallback)  # the house is read now, after the choice


async def run(hub: Hub, text: str, llm: "Intelligence | Provider | None" = None) -> Reply:
    started = time.monotonic()  # the shared deadline for all model work on this question starts here
    intent = interpret(text)
    if intent.kind == "unknown" and llm is not None and getattr(llm, "uses_model", True):
        return await _ask_model(hub, text, llm, started)
    kind = intent.kind
    answer = _answer(hub, intent)
    if answer is not None:
        return Reply(True, answer, kind)
    try:
        if kind == "empty":
            return Reply(False, "I did not hear anything.", kind)
        if kind == "help":
            return Reply(True, HELP_TEXT, kind)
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
            return _sent("lock the door", kind)
        if kind == "armed":
            # Always True: Jarvis can turn security on, but never off.
            if await hub.set_armed(True):
                return Reply(True, "Security is armed on the server. I sent this to the boards, but they do not confirm it.", kind)
            return Reply(False, "Security is armed on the server, but I could not reach the house. Camera and sensor warnings may not arrive.", kind)
        if kind == "water":
            hub.set_actuator("pump", ActuatorCommand(action="on", seconds=WATER_SECONDS))
            return _sent(f"run the pump for {WATER_SECONDS} seconds", kind)
        if kind == "silence":
            # Jarvis cannot tell who is speaking, so the Hub refuses this unless it is safe (see alarm.py).
            hub.set_actuator("buzzer", ActuatorCommand(action="off"))
            return _sent("silence the alarm", kind)
        if kind in ("actuator", "actuator_toggle"):
            device = NICE[intent.device]
            # The Hub decides what toggle means, so JARVIS and the app cannot disagree (see Hub._opposite).
            action = "toggle" if kind == "actuator_toggle" else "on" if intent.on else "off"
            sent = hub.set_actuator(intent.device, ActuatorCommand(action=action))
            return _sent(f"turn {sent['action']} the {device}", kind)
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
