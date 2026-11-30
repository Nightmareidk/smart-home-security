"""Jarvis: turns a sentence into one allowed action and says what happened.

This is the "brain" for both typing (the app's Jarvis tab) and speech (the voice program in ai/jarvis turns
speech into text and reads the reply out loud). Everything goes through the same Hub methods as the buttons
in the app, so the same safety rules apply.

The most important rule: Jarvis only does something when the WHOLE sentence is in COMMANDS. Looking for words
inside a sentence is only used to choose an answer. It must never lead to an action, because "don't arm the
system" contains all the words of "arm the system".

Jarvis never unlocks the door and never turns security off. It does not know who is speaking: the wake word
only wakes it up, it does not check whose voice it is. Anything allowed here can be done by anyone it hears.
"""
import re
from dataclasses import dataclass

from .hub import CommandFailed, CommandRefused, Hub
from .models import ActuatorCommand, DoorCommand

WATER_SECONDS = 10

HELP_TEXT = (
    "I can switch the light, grow light, fan, humidifier and heater, water the plants, lock the door, "
    "arm the security, silence the alarm, and tell you the temperature, humidity, mold risk, plants, door, "
    "who is home and any alerts. Give me one clear command at a time. "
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
NICE = {"light": "light", "growlight": "grow light", "fan": "fan", "humidifier": "humidifier", "heater": "heater"}


@dataclass(frozen=True)
class Intent:
    kind: str
    device: str | None = None
    on: bool | None = None
    reason: str | None = None  # only used to choose the words of the reply


@dataclass
class Reply:
    ok: bool
    text: str
    intent: str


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
STATE_QUESTION = re.compile(r"\b(?:on|off)(?: now| right now| currently| at the moment| today| in the \w+)*[?.!]*$")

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

# What a question is about. The first match wins.
QUESTION_TOPICS = (
    ("ask_mold", re.compile(r"\bmou?ld\b")),
    ("ask_env", re.compile(r"\b(?:temperature|humidity|humid|warm|hot|cold|climate|degrees)\b")),
    ("ask_plants", re.compile(r"\b(?:plants?|soil|moisture|thirsty)\b")),
    ("ask_door", re.compile(r"\bdoor\b|\blocked\b")),
    ("ask_people", re.compile(r"\bwho\b|\banyone\b|\bhome\b")),
    ("ask_alerts", re.compile(r"\b(?:alerts?|warnings?|notifications?)\b")),
    ("ask_status", re.compile(r"\b(?:everything|all)\b.*\b(?:ok|okay|fine|good|alright)\b|\bstatus\b|\bhouse\b")),
)
# The same for words that are not a question, such as "temperature" or "status".
OTHER_TOPICS = (
    ("ask_mold", re.compile(r"\bmou?ld\b")),
    ("ask_env", re.compile(r"\b(?:temperature|humidity|climate)\b")),
    ("ask_plants", re.compile(r"\b(?:plants?|soil)\b")),
    ("ask_people", re.compile(r"\bwho\b.*\b(?:home|here)\b|\banyone\b")),
    ("ask_alerts", re.compile(r"\balerts?\b")),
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
    if re.search(r"\bhelp\b|what can you do", t):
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
    return _find_topic(t, OTHER_TOPICS)


def _interpret_question(t: str) -> Intent:
    if _is_about_another_time(t):
        return Intent("history")
    if ADVICE.search(t) and (SUBJECT.search(t) or _mentions_control(t)):
        return Intent("rejected", reason="question")
    if CONTROL_IN_QUESTION.search(t) and _mentions_control(t):  # "is it safe to turn on the heater"
        return Intent("rejected", reason="question")
    devices = _find_devices(t)
    if len(devices) == 1 and STATE_QUESTION.search(t):
        return Intent("ask_device", device=devices.pop())
    return _find_topic(t, QUESTION_TOPICS)


def _find_topic(t: str, topics: tuple) -> Intent:
    for kind, pattern in topics:
        if pattern.search(t):
            return Intent(kind, reason="today" if re.search(r"\btoday\b", t) else None)
    return Intent("unknown")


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


# ---------------------------------------------------------------- answers
def _env_text(snap: dict) -> str:
    env = snap["env"]
    if "temp_c" not in env:
        return "I do not have a reading from the bathroom yet."
    return f"It is {env['temp_c']:.1f} degrees and {env['humidity']:.0f} percent humidity."


def _mold_text(snap: dict, hub: Hub) -> str:
    env, mold = snap["env"], snap["mold"]
    if "humidity" not in env:
        return "I do not have a reading from the bathroom yet."
    hum, temp = env["humidity"], env["temp_c"]
    if mold["risk"]:
        return f"Yes, there is a mold risk. Humidity is {hum:.0f} percent at {temp:.0f} degrees. Turn on the fan or open a window."
    if hum >= hub.s.mold_humidity_min and hub.s.mold_temp_min <= temp <= hub.s.mold_temp_max:
        return f"Conditions are building: {hum:.0f} percent humidity at {temp:.0f} degrees. Not an alert yet."
    return f"No mold risk right now. Humidity is {hum:.0f} percent."


def _plants_text(snap: dict, hub: Hub) -> str:
    soil = snap["soil"]
    if not soil:
        return "I do not have plant readings yet."
    parts = []
    for p in soil:
        dry = " and dry" if p["moisture_pct"] < hub.s.soil_dry_pct else ""
        parts.append(f"plant {p['id']} is at {p['moisture_pct']:.0f} percent{dry}")
    return ", ".join(parts).capitalize() + "."


def _people_text(snap: dict) -> str:
    home = [p["name"].title() for p in snap["people"] if p["present"]]
    if not home:
        return "I have not recognised anyone at home."
    return f"{_join(home)} {'is' if len(home) == 1 else 'are'} home."


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _alerts_text(hub: Hub, today: bool) -> str:
    limits = " I can only check open alerts, not alerts from a certain day." if today else ""
    open_alerts = hub.db.alerts(5, only_open=True)
    if not open_alerts:
        return f"There are no open alerts.{limits}"
    first = open_alerts[0]
    more = f" There are {len(open_alerts)} open alerts." if len(open_alerts) > 1 else ""
    return f"Latest open alert: {first['message']}{more}{limits}"


def _status_text(snap: dict, hub: Hub) -> str:
    bits = [f"The system is {'armed' if snap['armed'] else 'disarmed'}."]
    locked = snap["door"]["locked"]
    bits.append("The door is locked." if locked else "The door is unlocked." if locked is False else "I do not know the door state.")
    bits.append("There is a mold risk." if snap["mold"]["risk"] else "No mold risk.")
    offline = [n for n, up in snap["nodes"].items() if not up]
    if offline:
        bits.append(f"{_join(offline)} board is offline.")
    n_open = len(hub.db.alerts(50, only_open=True))
    bits.append(f"{n_open} open alert{'s' if n_open != 1 else ''}." if n_open else "No open alerts.")
    return " ".join(bits)


# ---------------------------------------------------------------- doing it
def _sent(what: str, kind: str) -> Reply:
    """The message was accepted for sending. Only a state message from the board can show that it worked."""
    return Reply(True, f"I sent the command to {what}. It is not confirmed yet.", kind)


def _why_not_silence(hub: Hub) -> str | None:
    """Jarvis cannot tell who is speaking, so an intruder must not be able to stop the alarm by talking."""
    fire = hub.state.fire
    if fire.get("flame") or fire.get("gas_level", 0) >= hub.s.gas_alert_level:
        return "The last flame or gas reading shows danger, so I have not silenced the alarm."
    # A limit of -1 means all of them. A newer warning must not hide an older critical alert.
    if any(alert["severity"] == "critical" for alert in hub.db.alerts(-1, only_open=True)):
        return "There is an open critical alert, so I have not done anything. Check the house, then press Got it on the alert in the app."
    return None


async def run(hub: Hub, text: str) -> Reply:
    intent = interpret(text)
    kind = intent.kind
    snap = hub.snapshot()
    try:
        if kind == "empty":
            return Reply(False, "I did not hear anything.", kind)
        if kind == "help":
            return Reply(True, HELP_TEXT, kind)
        if kind == "unknown":
            return Reply(False, "Sorry, I did not understand that. Say help to hear what I can do.", kind)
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
            problem = _why_not_silence(hub)
            if problem:
                return Reply(False, problem, kind)
            hub.set_actuator("buzzer", ActuatorCommand(action="off"))
            return _sent("silence the alarm", kind)
        if kind in ("actuator", "actuator_toggle"):
            device, on = NICE[intent.device], intent.on
            if kind == "actuator_toggle":
                state = snap["actuators"].get(intent.device)
                if state is None:
                    return Reply(False, f'I do not know if the {device} is on or off, so I have not done anything. Please say "turn on the {device}" or "turn off the {device}".', kind)
                on = not state
            hub.set_actuator(intent.device, ActuatorCommand(action="on" if on else "off"))
            return _sent(f"turn {'on' if on else 'off'} the {device}", kind)
        if kind == "ask_device":
            state = snap["actuators"].get(intent.device)
            if state is None:
                return Reply(True, f"I do not know yet if the {NICE[intent.device]} is on.", kind)
            return Reply(True, f"The {NICE[intent.device]} is {'on' if state else 'off'}.", kind)
        if kind == "ask_env":
            return Reply(True, _env_text(snap), kind)
        if kind == "ask_mold":
            return Reply(True, _mold_text(snap, hub), kind)
        if kind == "ask_plants":
            return Reply(True, _plants_text(snap, hub), kind)
        if kind == "ask_door":
            locked = snap["door"]["locked"]
            return Reply(True, "The door is locked." if locked else "The door is unlocked." if locked is False else "I do not know the door state yet.", kind)
        if kind == "ask_people":
            return Reply(True, _people_text(snap), kind)
        if kind == "ask_alerts":
            return Reply(True, _alerts_text(hub, today=intent.reason == "today"), kind)
        if kind == "ask_status":
            return Reply(True, _status_text(snap, hub), kind)
    except CommandRefused as e:
        return Reply(False, str(e), kind)
    except CommandFailed:
        return Reply(False, "I could not reach the house. Is the message broker running?", kind)
    return Reply(False, "Sorry, I did not understand that.", "unknown")
