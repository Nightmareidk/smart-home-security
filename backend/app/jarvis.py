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
import logging
import re
import time
from dataclasses import dataclass, replace

from . import history_rules
from . import jarvis_answers as answers
from .history import HistoryRequest, HistoryUnavailable, plan, window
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


def interpret(text: str) -> Intent:
    t = normalise(text)
    if not re.search(r"\w", t):
        return Intent("empty")
    command = find_command(t)
    if command:
        return command

    # It is not a command, so from here on Jarvis can only answer, ask or refuse.
    t = _strip_fillers(t)
    guarded = _guard(t)
    if guarded:
        return guarded
    if re.search(r"\bhelp\b|what can you do", t) and not DANGER.search(t):  # "help, there is a fire" is not a question about commands
        return Intent("help")
    if CREATIVE.search(t):
        return Intent("unsupported", reason="creative")
    if AI_STATUS.search(t):
        return Intent("ask_ai")
    if QUESTION.match(t):
        return _interpret_question(t)
    if UNLOCK.search(t):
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
    if FRESH_REPORT.search(t) and not history_rules.STAT_WORDS.search(t) and not _names_a_period(t):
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
    if ADVICE.search(t) and not DANGER.search(t) and not ALERT_WORDS.search(t) and (SUBJECT.search(t) or _mentions_control(t)):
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
    return Reply(True, f"I sent the command to {what}. It is not confirmed yet.", kind)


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
    return await _reply_for(hub, outcome, started, about_past, question)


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
    return Reply(True, _answer(hub, intent), intent.kind, by, outcome.fallback)  # the house is read now, after the choice


def _clarify(options: tuple[str, ...], by: str = "rules", fallback: str | None = None) -> Reply:
    text, suggestions = answers.clarification(options)
    return Reply(False, text, "ambiguous", by, fallback, options=tuple(options), suggestions=tuple(suggestions))


async def run(hub: Hub, text: str, llm: "Intelligence | Provider | None" = None) -> Reply:
    started = time.monotonic()  # the shared deadline for all model work on this question starts here
    intent = interpret(text)
    if (intent.kind == "unknown" or intent.weak) and llm is not None and getattr(llm, "uses_model", True):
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
        return Reply(True, answer, kind)
    try:
        if kind == "empty":
            return Reply(False, "I did not hear anything.", kind)
        if kind == "help":
            return Reply(True, HELP_TEXT, kind)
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
