"""The words of JARVIS's answers about the house right now.

Each function takes facts from house_tools.py and returns a sentence. Nothing here can look up or change anything,
so the facts and the words can be tested separately. The voice program reads these answers aloud, so they are
plain sentences, with the most important one first.
"""
import re

DEVICES = {
    "light": "light",
    "growlight": "grow light",
    "pump": "pump",
    "fan": "fan",
    "humidifier": "humidifier",
    "heater": "heater",
    "buzzer": "buzzer",
}
BOARDS = {"plant": "plant", "door": "door", "cam": "camera"}
READINGS = {  # what to call each reading, and how to write its value
    "temperature": ("temperature", lambda v: f"{v:.1f}°C"),
    "humidity": ("humidity", lambda v: f"{v:.0f}%"),
    "air_quality": ("air quality", lambda v: f"{v:g} out of 100"),
    "pressure": ("air pressure", lambda v: f"{v:.0f} hPa"),
    "soil_moisture": ("soil moisture", lambda v: f"{v:g}%"),
}
ALERT_TYPES = {
    "fire": "fire",
    "intrusion": "possible intruder",
    "door_failed_attempts": "failed door attempts",
    "mold_risk": "mold risk",
    "plant_dry": "dry plant",
    "node_offline": "board offline",
    "unknown_person": "unknown person",
}
UNCONFIRMED = {
    "mqtt": "the connection to the broker",
    "flame": "the flame reading",
    "gas": "the gas reading",
    "door_lock": "the door lock",
    **{f"{board}_board": f"the {name} board" for board, name in BOARDS.items()},
}
NO_BROKER = "the server is not connected to the MQTT broker"


# ---------------------------------------------------------------- small pieces
def join(items: list[str], word: str = "and") -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} {word} {items[-1]}"


def count(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else many or one + 's'}"


def ago(seconds: float | None) -> str:
    """Rounded down, so it never says that something is older than it is. Empty if it is not known."""
    if seconds is None:
        return ""
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute"), (1, "second")):
        if seconds >= size:
            return f"{count(int(seconds // size), unit)} ago"
    return "just now"


def _with(text: str, when: str) -> str:
    return f"{text} {when}" if when else text


def _sentence(text: str) -> str:
    text = text.strip()
    return text if text.endswith((".", "!", "?")) else f"{text}."


def _problem(problem: str | None, board: str | None = "plant") -> str:
    return {"mqtt_disconnected": NO_BROKER, "board_offline": f"the {BOARDS.get(board or '', board)} board is offline"}.get(problem or "", "")


def _problem_sentence(problem: str | None, board: str | None = "plant") -> str:
    text = _problem(problem, board)
    return f" {text[0].upper()}{text[1:]}." if text else ""


# ---------------------------------------------------------------- readings
def _label(reading: dict) -> str:
    name = READINGS[reading["sensor"]][0]
    return f"{name} for plant {reading['plant']}" if "plant" in reading else name


def _reading_name(reading: dict) -> str:
    """For example "soil moisture reading for plant 1"."""
    name = READINGS[reading["sensor"]][0]
    return f"{name} reading for plant {reading['plant']}" if "plant" in reading else f"{name} reading"


def _value(reading: dict) -> str:
    return READINGS[reading["sensor"]][1](reading["value"])


def readings(*items: dict) -> str:
    """One sentence for readings that arrived together, otherwise one for each."""
    alike = len({(r["status"], r["age_seconds"], r["problem"], r["value"] is None) for r in items}) == 1
    if len(items) > 1 and (not alike or items[0]["status"] == "invalid"):
        return " ".join(readings(r) for r in items)

    first, one = items[0], len(items) == 1
    names = [_label(r) for r in items]
    it, them, was = ("It", "it", "was") if one else ("They", "them", "were")
    when = ago(first["age_seconds"])
    if first["value"] is None:
        if first["status"] == "invalid":
            return f"The {_reading_name(first)} I received was not valid, so I cannot tell you the {names[0]}."
        if first["sensor"] in ("air_quality", "pressure"):  # a board does not have to send these, so "yet" could be wrong
            return f"I do not have a current {join(names, 'or')} reading.{_problem_sentence(first['problem'])}"
        return f"I have not received a {join(names, 'or')} reading yet.{_problem_sentence(first['problem'])}"
    if first["status"] == "fresh":
        return f"The {join([f'{n} is {_value(r)}' for n, r in zip(names, items)], 'and the')}. {it} {was} last updated {when}."

    last = f"The last recorded {join([f'{n} was {_value(r)}' for n, r in zip(names, items)], 'and the last recorded')}"
    if first["status"] == "stale":
        return f"{last}, but {'this reading is' if one else 'these readings are'} outdated. {it} {was} received {when}."
    if first["status"] == "unknown_time":
        return f"{last}, but I do not know when {it.lower()} {was} measured, so I cannot confirm {them} now."
    received = f", received {when}" if when else ""
    if first["status"] == "invalid":
        return f"The newest {_reading_name(first)} was not valid. {last}{received}, so I cannot confirm it now."
    if first["status"] == "restored":
        return f"{last}{received}, before the server restarted, so I cannot confirm {them} now."
    return f"{last}{received}, but {_problem(first['problem'])}, so I cannot confirm {them} now."


def environment(status: dict, about: str | None) -> str:
    found = status["readings"]
    if about:
        return readings(found[about])
    both = (found["temperature"], found["humidity"])
    old = [_label(r) for r in both if r["status"] != "fresh"]
    if not old:
        return readings(*both)
    if len(old) == 1:
        return f"{readings(*both)} I cannot fully assess the room environment without a current {old[0]} reading."
    return f"{readings(*both)} I cannot assess the room environment without current {join(old)} readings."


# Only new readings can end a warning. Missing ones never do, and neither does pressing Got it.
EARLIER_WARNING = "There was a mold warning earlier. I cannot tell if the risk has ended."


def _mold_risk(state: dict) -> str:
    """If readings were missing after the warning, nobody knows if the air stayed damp, so this does not say that it did."""
    if state["measured_seconds"] >= state["needed_seconds"]:
        return "There is a mold risk."
    return "The air is damp and warm, and an earlier mold warning has not ended."


def mold(status: dict, open_alerts: dict) -> str:
    found, state = status["readings"], status["mold"]
    both = readings(found["temperature"], found["humidity"])
    # "info" is the message that says the levels are safe again.
    n = sum(g["count"] for g in open_alerts["types"] if g["type"] == "mold_risk" and g["severity"] != "info")
    warnings = f"There {'is' if n == 1 else 'are'} {count(n, 'open mold warning')}" if n else ""

    if state["status"] == "risk":
        risk = _mold_risk(state)
        if state["measured_seconds"] >= state["needed_seconds"]:
            risk = f"Yes, {risk[0].lower()}{risk[1:]}"
        else:
            risk += " Some readings were missing, so I started measuring the time again."
        return f"{risk} {both} Turn on the fan or open a window."
    if state["status"] == "building":
        if not warnings:
            return f"Conditions are building, but there is no mold alert yet. {both}"
        return f"Conditions are building, but they have not lasted long enough for a new mold warning. {warnings}. {both}"
    if state["status"] == "low":
        return f"No mold risk right now. {readings(found['humidity'])}" + (f" {warnings} from earlier." if warnings else "")

    parts = [f"I cannot confirm the mold risk right now. {both}"]
    if found["temperature"]["status"] == found["humidity"]["status"] == "fresh":
        parts.append("The server has reconnected to the MQTT broker, so I need a new reading of both.")
    if warnings:
        parts.append(f"{warnings}. I cannot tell if the risk has ended.")
    elif state["last_known"] == "risk":
        parts.append(EARLIER_WARNING)
    return " ".join(parts)


def plants(status: dict) -> str:
    if not status["plants"]:
        text = "The soil readings I received were not valid." if status["status"] == "invalid" else "I have not received any soil readings yet."
        return text + _problem_sentence(status["problem"])
    parts = []
    for plant in status["plants"]:
        parts.append(readings(plant))
        if plant["below_dry_limit"]:
            parts.append(f"It {'is' if plant['status'] == 'fresh' else 'was'} below the dry limit of {status['dry_limit']:g}%.")
    return " ".join(parts)


# ---------------------------------------------------------------- devices, door and security
def _report(item: dict, name: str, unknown: str) -> str:
    """The last report of something that only reports changes."""
    if item["state"] is None:
        if item["status"] == "invalid":
            text = f"The report I received about the {name} was not valid, so {unknown}."
        else:
            text = f"I have not received a report about the {name}, so {unknown}.{_problem_sentence(item['problem'], item['board'])}"
    else:
        doubt = {
            "stale": "the server has reconnected to the MQTT broker since then",
            "unknown_time": "I do not know when",
            "invalid": "the newest report was not valid",
            "disconnected": _problem(item["problem"], item["board"]),
        }.get(item["status"])
        text = _with(f"The {name.removesuffix(' lock')} was last reported as {item['state']}", ago(item["age_seconds"]))
        text += f", but {doubt}, so I cannot confirm its current state." if doubt else "."
    command = item["pending_command"]
    if command:
        action = f"turn it {command['action']}" if command["action"] in ("on", "off") else f"{command['action']} it"
        text += f" {_with(f'A command to {action} was sent', ago(command['age_seconds']))}, but it is not confirmed yet."
    refused = item.get("refused_command")
    if refused:
        action = f"turn it {refused['action']}" if refused["action"] in ("on", "off") else f"{refused['action']} it"
        text += f" The message broker refused the last command to {action}, so it never reached the board."
    return text


def device(item: dict, working: bool = False) -> str:
    text = _report(item, DEVICES[item["device"]], "I do not know if it is on or off")
    return f"{text} This report cannot show if it is physically working." if working and item["state"] else text


def devices(status: dict, names: list[str]) -> str:
    chosen = [status["devices"][name] for name in names or status["devices"]]
    silent = [d for d in chosen if d["status"] == "unknown" and not d["pending_command"]]
    parts = [device(d) for d in chosen if d not in silent]
    if silent:
        parts.append(f"I have no reports about the {join([DEVICES[d['device']] for d in silent], 'or')}.")
    return " ".join(parts)


def door(status: dict, about_open: bool = False) -> str:
    text = _report(status, "door lock", "I do not know if it is locked")
    return f"{text} I can only check the lock, not whether the door is open." if about_open else text


def security(status: dict, details: bool = True) -> str:
    text = f"Security is {'armed' if status['armed'] else 'not armed'} on the server."
    if details and not status["mqtt_connected"]:
        text += f" But {NO_BROKER}, so it cannot receive camera, sensor or door events."
    if details and status["open_critical_alerts"]:
        text += f" There {'is' if status['open_critical_alerts'] == 1 else 'are'} {count(status['open_critical_alerts'], 'open critical alert')}."
    return text


# ---------------------------------------------------------------- alerts
def _critical(status: dict) -> list[str]:
    n = status["critical"]
    if not n:
        return []
    return [f"There {'is' if n == 1 else 'are'} {count(n, 'open critical alert')}. The latest is: {_sentence(status['latest_critical']['message'])}"]


def _total(status: dict) -> str:
    total = status["total"]
    if not total:
        return "There are no open alerts."
    kinds = {"critical": ("critical alert", None), "warning": ("warning", None), "info": ("information message", None)}
    parts = [count(status[kind], *words) for kind, words in kinds.items() if status[kind]]
    return f"There {'is' if total == 1 else 'are'} {count(total, 'open alert')} in total: {join(parts)}."


def alerts(status: dict, about: str | None = None) -> str:
    parts = _critical(status)
    if about == "critical" and not parts:
        parts.append("There are no open critical alerts.")
    if status["latest"] and not (status["latest_critical"] and status["latest"]["id"] == status["latest_critical"]["id"]):
        parts.append(f"Latest open alert: {_sentence(status['latest']['message'])}")
    if status["total"] or about != "critical":
        parts.append(_total(status))
    types: dict[str, int] = {}
    for group in status["types"]:
        types[group["type"]] = types.get(group["type"], 0) + group["count"]
    if types:
        named = [f"{ALERT_TYPES.get(kind, kind.replace('_', ' '))} ({n})" for kind, n in types.items()]
        parts.append(f"The {'type is' if len(named) == 1 else 'types are'}: {join(named)}.")
    if about == "today":
        parts.append("I can only check open alerts, not alerts from a certain day.")
    return " ".join(parts)


# ---------------------------------------------------------------- fire, gas and safety
def _dangers(fire: dict) -> list[str]:
    now, before = [], []
    for sensor in (fire["flame"], fire["gas"]):
        when = ago(sensor["age_seconds"])
        if sensor["danger"] and sensor["status"] == "fresh":
            what = (
                "the flame sensor is detecting a flame"
                if sensor["sensor"] == "flame"
                else f"the gas level is {sensor['value']:g} out of 100, which is at or above the limit of {fire['gas_limit']:g}"
            )
            now.append(f"Danger: {what}, updated {when}.")
        elif sensor["danger"]:
            level = "" if sensor["sensor"] == "flame" else f" at {sensor['value']:g} out of 100"
            time = f", {when}" if when else ", but I do not know when"
            if sensor["status"] == "restored":
                time = f"{time}, before the server restarted"
            before.append(
                f"Warning: the last {sensor['sensor']} reading showed danger{level}{time}. "
                "I cannot confirm it now, but treat it as a real danger until a new reading shows otherwise."
            )
    found = now + before
    return [*found, "Check the house now. If you see fire or smell gas, leave and call emergency services."] if found else []


def _no_danger(fire: dict, about: str | None) -> list[str]:
    """What the sensors that do not show danger can and cannot tell."""
    parts = []
    for sensor in (fire["flame"], fire["gas"]):
        name, when = sensor["sensor"], ago(sensor["age_seconds"])
        if sensor["danger"] or (about and about != name):
            continue
        if sensor["status"] == "fresh":
            parts.append(
                f"The flame sensor detected no flame in its latest reading, {when}."
                if name == "flame"
                else f"The gas level is {sensor['value']:g} out of 100, which is below the limit of {fire['gas_limit']:g}, updated {when}."
            )
        elif sensor["value"] is None:
            parts.append(
                f"The {name} reading I received was not valid."
                if sensor["status"] == "invalid"
                else f"I have not received a {name} reading yet.{_problem_sentence(sensor['problem'])}"
            )
        else:
            doubt = {
                "stale": "it is outdated",
                "unknown_time": "I do not know when it was measured",
                "invalid": "the newest one was not valid",
                "restored": "it was saved before the server restarted",
            }.get(sensor["status"]) or _problem(sensor["problem"])
            parts.append(f"The last {name} reading showed no danger{f', {when}' if when else ''}, but {doubt}.")
    return parts


def _limits(unconfirmed: list[str], open_alerts: dict, dangers: list[str]) -> list[str]:
    """What the checks cannot show. After a danger this would sound too mild, so it is left out."""
    if dangers:
        return []
    reasons = ["there is an open critical alert"] if open_alerts["has_open_critical"] else []
    if unconfirmed:
        reasons.append(f"I have no current information about {join([UNCONFIRMED[name] for name in unconfirmed], 'or')}")
    if reasons:
        return [f"I cannot confirm that the house is safe, because {join(reasons)}."]
    return ["These checks cannot prove that the whole house is safe."]


def safety(fire: dict, open_alerts: dict, about: str | None = None) -> str:
    """Any danger and any critical alert come first, whichever sensor the question was about."""
    unconfirmed = [name for name in fire["unconfirmed"] if about in (None, name)]
    dangers = _dangers(fire)
    # Asked about one sensor: the other one matters too, if it cannot be checked.
    other = {"flame": "gas", "gas": "flame"}.get(about or "")
    unknown = [] if not other or other not in fire["unconfirmed"] or fire[other]["danger"] else [
        f"I have no reliable {other} reading, so I cannot tell you if there is {'a fire' if other == 'flame' else 'a gas leak'}."
    ]
    return " ".join([*dangers, *_critical(open_alerts), *_no_danger(fire, about), *unknown, *_limits(unconfirmed, open_alerts, dangers)])


# ---------------------------------------------------------------- connections
def _broker(mqtt: dict) -> str:
    when = ago(mqtt["age_seconds"])
    if mqtt["status"] == "connected":
        return f"The server received your message. It connected to the MQTT broker {when}, and it is still connected."
    if mqtt.get("refused"):
        return (
            "The server received your message, but the MQTT broker refused its login, so it is not connected. "
            "Check the server's MQTT username and password."
        )
    lost = f"It lost the connection {when}." if when else "It has not connected since the server started."
    return f"The server received your message, but it is not connected to the MQTT broker. {lost}"


def _boards(boards: list[dict]) -> list[str]:
    names: dict[str, list[str]] = {}
    for board in boards:
        names.setdefault(board["status"], []).append(BOARDS[board["board"]])
    parts = []
    for status, found in names.items():
        one = len(found) == 1
        which = f"{join(found)} {'board' if one else 'boards'}"
        parts.append({
            "offline": f"The {which} {'is' if one else 'are'} offline.",
            "online": f"The {which} {'is' if one else 'are'} online.",
            "conflicting": f"The {which} {'was' if one else 'were'} reported as offline, but new data has arrived since then.",
            "unknown": f"I have no status from the {which}.",
            "cannot_check": f"I cannot check the {which} without the broker.",
            "not_confirmed": f"The status of the {which} has not been confirmed since the server reconnected.",
        }[status])
    if "online" in names:
        parts.append("Online means that a board is connected to the broker. It does not prove that its sensors or devices work.")
    return parts


def _sensors(sensors: list[dict]) -> list[str]:
    names: dict[tuple, list[str]] = {}
    for sensor in sensors:
        when = ago(sensor["age_seconds"])
        names.setdefault((sensor["status"], when), []).append(sensor["source"])
    parts = []
    for (status, when), found in names.items():
        updated = f" They were last updated {when}." if when else ""
        parts.append({
            "fresh": f"The {join(found)} readings were last updated {when}.",
            "stale": f"The {join(found)} readings are outdated.{updated}",
            "missing": f"I have not received any {join(found, 'or')} readings.",
            "invalid": f"The newest {join(found)} readings were not valid." + (f" The last valid ones arrived {when}." if when else ""),
            "unknown_time": f"I do not know when the {join(found)} readings were measured.",
            "disconnected": f"New {join(found)} readings cannot arrive now.{updated}",
            "restored": f"The {join(found)} readings were saved before the server restarted, so they are not current.",
        }[status])
    return parts


def connection(status: dict, about: str | None = None) -> str:
    broker, boards, sensors = _broker(status["mqtt"]), _boards(status["boards"]), _sensors(status["sensors"])
    if about == "mqtt":
        return broker
    if about == "when":
        return " ".join(sensors)
    if about == "why":
        if all(sensor["status"] == "fresh" for sensor in status["sensors"]):
            return " ".join(["I am receiving new readings from every sensor.", *sensors])
        if status["mqtt"]["status"] != "connected":
            return " ".join([f"New readings cannot arrive because {NO_BROKER}.", *sensors])
        if any(board["board"] == "plant" and board["status"] == "offline" for board in status["boards"]):
            return " ".join(["New readings cannot arrive because the plant board is offline. It has all the sensors.", *sensors])
        return " ".join([broker, *sensors, *boards, "I cannot tell if the cause is a sensor, the board or its Wi-Fi."])
    return " ".join([broker, *boards, *sensors])


# ---------------------------------------------------------------- the whole house
def summary(house: dict) -> str:
    dangers = _dangers(house["fire_and_gas"])
    parts = [*dangers, *_critical(house["alerts"])]
    if house["connectivity"]["mqtt"]["status"] != "connected":
        # Otherwise nearly every sentence would say this again.
        parts.append(f"{NO_BROKER[0].upper()}{NO_BROKER[1:]}, so I cannot confirm anything about the sensors, devices, door or boards.")
        end = [] if dangers else ["I cannot confirm that the house is safe."]
        return " ".join([*parts, security(house["security"], details=False), _total(house["alerts"]), *end])

    parts += _no_danger(house["fire_and_gas"], None)
    climate, risk = house["environment"]["readings"], house["environment"]["mold"]
    parts += [security(house["security"], details=False), door(house["door"]), readings(climate["temperature"], climate["humidity"])]
    if risk["status"] == "risk":
        parts.append(_mold_risk(risk))
    elif risk["status"] == "unknown":
        parts.append(EARLIER_WARNING if risk["last_known"] == "risk" else "I cannot check the mold risk now.")
    parts += [f"Plant {p['plant']} is dry ({p['value']:g}%)." for p in house["plants"]["plants"] if p["status"] == "fresh" and p["below_dry_limit"]]
    old = [f"plant {p['plant']}" for p in house["plants"]["plants"] if p["status"] != "fresh"]
    if old or not house["plants"]["plants"]:
        parts.append(f"I have no current soil reading for {join(old, 'or')}." if old else plants(house["plants"]))
    parts.append("The server is connected to the MQTT broker.")
    parts += _boards([board for board in house["connectivity"]["boards"] if board["status"] in ("offline", "conflicting")])
    return " ".join([*parts, _total(house["alerts"]), *_limits(house["unconfirmed"], house["alerts"], dangers)])


def people(found: list[dict]) -> str:
    home = [p["name"].title() for p in found if p["present"]]
    return f"{join(home)} {'is' if len(home) == 1 else 'are'} home." if home else "I have not recognised anyone at home."


# ---------------------------------------------------------------- asking what was meant
# What each clarification option is called, and a whole question that the rules understand for it (a test checks that each
# example gets exactly that option's tool and focus). JARVIS has no memory of the last question yet, so it asks the user to
# ask again in full instead of waiting for a one-word answer.
CLARIFY = {
    "temperature": ("the temperature", "What is the temperature?"),
    "humidity": ("the humidity in the air", "What is the humidity?"),
    "air_quality": ("the air quality", "What is the air quality?"),
    "pressure": ("the air pressure", "What is the air pressure?"),
    "mold": ("the mold risk", "Is there a mold risk?"),
    "room": ("the temperature and humidity of the room", "What are the room conditions?"),
    "plants": ("the soil moisture of your plants", "How are my plants?"),
    "devices": ("which devices are on", "Which devices are on?"),
    **{device: (f"the {name}", f"Is the {name} on?") for device, name in DEVICES.items()},
    "door": ("the door lock", "Is the door locked?"),
    "security": ("the security system", "Is security armed?"),
    "fire_and_gas": ("the fire and gas sensors", "Is there a fire or gas danger?"),
    "alerts": ("the open alerts", "Are there any alerts?"),
    "connectivity": ("the connections and sensor updates", "Are the sensors connected?"),
    "mqtt": ("the connection to the MQTT broker", "Is MQTT connected?"),
    "summary": ("a summary of the whole house", "Give me a status report."),
}
WHICH_DEVICE = ("fan", "growlight", "pump")  # the examples when it is not clear which device was meant


def clarification(options: tuple[str, ...]) -> tuple[str, list[str]]:
    """The question back, and the whole questions it suggests. Only these words: never a model's text."""
    if options == ("device",):
        examples = [CLARIFY[d][1] for d in WHICH_DEVICE]
        return f'Which device do you mean? Try asking about one device, such as "{examples[0]}", "{examples[1]}" or "{examples[2]}"', examples
    (a, x), (b, y) = CLARIFY[options[0]], CLARIFY[options[1]]
    return f'Do you mean {a} or {b}? Try asking "{x}" or "{y}"', [x, y]


# ---------------------------------------------------------------- two things at once (Stage 2.3.6)
NARROW = "I can answer up to two things in one question. Please ask about fewer things at a time, or ask for a status report."


def narrow(options: tuple[str, ...]) -> tuple[str, list[str]]:
    """More than two things were asked: nothing is left out silently. The suggestions are whole read-only questions."""
    suggestions = [CLARIFY[o][1] for o in options[:2] if o in CLARIFY] + ["Give me a status report."]
    return f"{NARROW} Try asking {join([f'\"{s}\"' for s in suggestions], 'or')}", suggestions


# ---------------------------------------------------------------- history (Stage 2.3.6, docs/JARVIS_HISTORY.md)
# Only words and numbers that history.py worked out from the saved readings. Nothing here reads the database.
HISTORY_NAMES = {"temperature": "temperature", "humidity": "humidity", "air_quality": "air quality", "soil_moisture": "soil moisture"}
_UNIT = {"temperature": "°C", "humidity": "%", "air_quality": " out of 100", "soil_moisture": "%"}
_DIFFERENCE = {"temperature": ("°C", "°C"), "humidity": (" percentage point", " percentage points"),
               "air_quality": (" point", " points"), "soil_moisture": (" percentage point", " percentage points")}
PERIOD_LABELS = {
    "last_hour": "in the last hour", "last_6_hours": "in the last 6 hours", "last_12_hours": "in the last 12 hours",
    "last_24_hours": "in the last 24 hours", "today": "today so far", "yesterday": "yesterday",
    "last_3_days": "in the last 3 days", "last_7_days": "in the last 7 days", "this_morning": "since 06:00 this morning",
    "previous_day": "the day before", "previous_last_hour": "in the hour before that",
    "previous_last_6_hours": "in the 6 hours before that", "previous_last_12_hours": "in the 12 hours before that",
    "previous_last_24_hours": "in the 24 hours before that", "previous_last_3_days": "in the 3 days before that",
    "previous_last_7_days": "in the 7 days before that",
}
STAT_WORDS = {"average": "average", "minimum": "lowest", "maximum": "highest", "latest": "last", "range": "range"}
NOT_A_MESSAGE_COUNT = "The server saves at most one reading every {s:g} seconds, so this is not the number of messages the sensor sent."
NO_ALERT_PROOF = ("That does not prove that nothing happened: alerts are only raised while the server is running and the "
                  "sensors are reporting.")
ACCESS_MEANING = ("A successful access event means the door was allowed to unlock (by fingerprint, keypad, face or the app). "
                  "There is no sensor that shows whether the door was physically opened.")
HISTORY_PERIODS = ("the last hour, the last 6, 12 or 24 hours, today, yesterday, the last 3 or 7 days, and since this "
                   "morning (from 06:00)")
HISTORY_LIMITS = {
    "pressure": "Air pressure readings are not saved, so I cannot tell you about earlier air pressure. I can tell you the current air pressure.",
    "gas": "Gas levels are not saved over time, so I cannot tell you about earlier gas levels. A gas danger raises a fire alert, "
           'and I can tell you about those, for example "Were there any fire alerts yesterday?"',
    "flame": "Flame sensor readings are not saved over time. A flame raises a fire alert, and I can tell you about those, for "
             'example "Were there any fire alerts yesterday?"',
    "door_lock": "Changes of the door lock are not saved, and there is no sensor that shows whether the door is open, so I "
                 "cannot tell you when it was locked, unlocked or opened. I can tell you how the lock is now, or about door "
                 'access events, for example "How many door access events were there today?"',
    "devices": "Device on and off reports are not saved, so I cannot tell you when a device was on or for how long. I can "
               "tell you whether it is on now.",
    "security": "Changes of the security setting are not saved, so I cannot tell you when it was armed. I can tell you whether "
                "it is armed now.",
    "people": "I do not keep a record of who was home or who used the door, and I do not share who it was.",
    "period": f"I can only answer about these periods: {HISTORY_PERIODS}. Please ask again with one of them.",
    "future": "I cannot predict future readings. I can tell you the current readings and what was recorded in the past.",
    "connection": "Connection and board changes are not saved, so I cannot tell you how they were earlier. I can tell you "
                  "how they are now and when each sensor last reported.",
    "plant_range": "I can only answer about plants 0 to 15.",
    "morning_not_started": "It is not 06:00 yet, so this morning has not started. Ask about today or the last hour instead.",
    "unknown": "I can answer about saved temperature, humidity, air quality and soil moisture readings, alerts and door "
               f"access events, for these periods: {HISTORY_PERIODS}.",
    "timeout": "Reading the saved history took too long, so I stopped. Please try a shorter period.",
    "cancelled": "Reading the saved history was stopped.",
    "error": "I could not read the saved history right now, so I cannot answer that. The Analytics screen may show it.",
}


def number(value: float) -> str:
    """One decimal at most, without a trailing .0: 22, 22.4, -3.5. Never "-0"."""
    text = f"{value:.1f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def amount(metric: str, value: float) -> str:
    return f"{number(value)}{_UNIT[metric]}"


def difference(metric: str, value: float) -> str:
    one, many = _DIFFERENCE[metric]
    size = number(abs(value))
    return f"{size}{one if size == '1' else many}"


def at(ts: float, now: float, zone) -> str:
    """When, in the house's time zone: "at 14:03", "at 14:03 yesterday" or "on 5 December at 14:03"."""
    from datetime import datetime, timedelta

    when, today = datetime.fromtimestamp(ts, zone), datetime.fromtimestamp(now, zone).date()
    clock = when.strftime("%H:%M")
    if when.date() == today:
        return f"at {clock}"
    if when.date() == today - timedelta(days=1):
        return f"at {clock} yesterday"
    return f"on {when.day} {when.strftime('%B')} at {clock}"


def _period_label(w) -> str:
    return PERIOD_LABELS.get(w.period, "in that period")


def _capital(text: str) -> str:
    return text[0].upper() + text[1:] if text else text


def _readings(n: int) -> str:
    return f"{n:,} reading" if n == 1 else f"{n:,} readings"


def _stat_value(statistic: str, s) -> float | None:
    """The number a statistic stands for. summary is compared by its average."""
    return {"average": s.average, "summary": s.average, "minimum": s.low, "maximum": s.high,
            "latest": s.latest[1] if s.latest else None, "range": None if s.low is None else s.high - s.low,
            "count": s.count}[statistic]


def _notes(s, metric: str, label: str = "in this period") -> list[str]:
    """What the reader should know about the data behind a number: one reading only, gaps, values left out."""
    notes = []
    if s.count == 1:
        notes.append(f"Only one reading was saved {label}.")
    elif s.count and s.coverage and s.coverage.gaps:
        percent = int(s.coverage.fraction * 100)
        share = "less than 1%" if percent < 1 else f"about {min(percent, 99)}%"
        where = "the period" if label == "in this period" else label.removeprefix("in ")
        notes.append(f"Some parts of {where} have no recorded data: the readings cover {share} of it.")
    if s.invalid:
        notes.append(f"{_capital(count(s.invalid, 'saved value'))} outside what the sensor can measure {'was' if s.invalid == 1 else 'were'} left out.")
    return notes


def _of(name: str, what: str = "readings") -> str:
    """ "temperature readings", or "soil moisture readings for plant 1" (never "plant 1 readings")."""
    base, _, plant = name.partition(" for ")
    return f"{base} {what} for {plant}" if plant else f"{name} {what}"


def _times(times, value_text: str, now: float, zone) -> str:
    n, first, last = times
    if n == 1:
        return f", {at(first, now, zone)}"
    return f". That value was recorded {n} times, first {at(first, now, zone)} and last {at(last, now, zone)}"


def _trend_sentence(t, metric: str, name: str, label: str) -> str:
    if t is None or t.verdict == "insufficient":
        return (f"There are not enough saved {_of(name)} {label} to tell a trend: I need at least 6 readings, spread over the "
                "period, that cover at least half of it.")
    if t.verdict == "stable":
        return f"The recorded {name} stayed about stable {label} (a change of {difference(metric, t.change)})."
    word = "rose" if t.verdict == "increasing" else "fell"
    return (f"The recorded {name} {word} {label}, by about {difference(metric, t.change)} "
            f"(from about {amount(metric, t.start_value)} to {amount(metric, t.end_value)}).")


def _sensor(statistic: str, metric: str, name: str, s, now: float, zone, store_interval: float) -> str:
    """One series in one period. No reading: says so, never a number."""
    label = _period_label(s.window)
    if not s.count:
        return " ".join([f"No {_of(name)} were recorded {label}.", *_notes(s, metric)])
    n = _readings(s.count)
    if statistic == "average":
        text = f"The average recorded {name} {label} was {amount(metric, s.average)}, from {n}."
    elif statistic in ("minimum", "maximum"):
        value, times = (s.low, s.low_times) if statistic == "minimum" else (s.high, s.high_times)
        text = f"The {STAT_WORDS[statistic]} recorded {name} {label} was {amount(metric, value)}"
        if times and times[0] > 1:
            text += f", from {n}{_times(times, amount(metric, value), now, zone)}."
        else:
            text += f"{_times(times, '', now, zone) if times else ''}, from {n}."
    elif statistic == "range":
        text = (f"The recorded {name} {label} varied by {difference(metric, s.high - s.low)}, from "
                f"{amount(metric, s.low)} to {amount(metric, s.high)}, across {n}.")
    elif statistic == "latest":
        text = f"The last {name} recorded {label} was {amount(metric, s.latest[1])}, {at(s.latest[0], now, zone)}."
    elif statistic == "count":
        text = f"{s.count:,} {_of(name, 'reading was' if s.count == 1 else 'readings were')} saved {label}. {NOT_A_MESSAGE_COUNT.format(s=store_interval)}"
    elif statistic == "trend":
        return " ".join([_trend_sentence(s.trend, metric, name, label), *_notes(s, metric)])
    else:  # summary
        text = (f"{_capital(label)}, the recorded {name} averaged {amount(metric, s.average)}, with a lowest of "
                f"{amount(metric, s.low)} and a highest of {amount(metric, s.high)}, from {n}.")
        if s.trend and s.trend.verdict != "insufficient":
            text += " " + _trend_sentence(s.trend, metric, name, "over the period")
    return " ".join([text, *_notes(s, metric)])


def _compare_previous(statistic: str, metric: str, name: str, now_s, then_s, store_interval: float) -> str:
    stat = "average" if statistic == "summary" else statistic
    a, b = _period_label(now_s.window), _period_label(then_s.window)
    if then_s.window.period == "previous_day":
        b = "yesterday" if now_s.window.period == "today" else "the day before yesterday"
    whole = " (the whole day)" if then_s.window.calendar else ""
    parts = []
    if stat == "count":
        parts.append(f"{now_s.count:,} {_of(name, 'reading was' if now_s.count == 1 else 'readings were')} saved {a}, "
                     f"and {then_s.count:,} {b}{whole}. {NOT_A_MESSAGE_COUNT.format(s=store_interval)}")
    else:
        for s, label in ((now_s, a), (then_s, b)):
            if not s.count:
                parts.append(f"No {_of(name)} were recorded {label}.")
        if now_s.count and then_s.count:
            x, y = _stat_value(stat, now_s), _stat_value(stat, then_s)
            word = {"range": "range of the recorded"}.get(stat, f"{STAT_WORDS[stat]} recorded")
            fmt = (lambda v: difference(metric, v)) if stat == "range" else (lambda v: amount(metric, v))
            parts.append(f"The {word} {name} {a} was {fmt(x)}, from {_readings(now_s.count)}. "
                         f"{_capital(b)}{whole} it was {fmt(y)}, from {_readings(then_s.count)}.")
            d = x - y
            if number(abs(d)) == "0":
                parts.append("That is about the same.")
            else:
                parts.append(f"That is {difference(metric, d)} {'higher' if d > 0 else 'lower'} {a}.")
        else:
            present = now_s if now_s.count else then_s if then_s.count else None
            if present is not None:
                x = _stat_value(stat, present)
                word = {"range": "range of the recorded"}.get(stat, f"{STAT_WORDS[stat]} recorded")
                fmt = difference(metric, x) if stat == "range" else amount(metric, x)
                parts.append(f"The {word} {name} {_period_label(present.window) if present is now_s else b} was {fmt}, from "
                             f"{_readings(present.count)}, so I cannot compare the two periods.")
            else:
                parts.append("So I cannot compare the two periods.")
    if now_s.window.open and now_s.window.calendar:
        parts.append("Today is not over yet, so this can still change.")
    for s, label in ((now_s, a), (then_s, b)):
        if s.count:
            parts += _notes(s, metric, label)
    return " ".join(parts)


def _compare_now(statistic: str, metric: str, name: str, s, current: dict | None, now: float, zone) -> str:
    """The reading now with a value from the past. A reading that is not current is never compared as if it were."""
    past = _sensor(statistic, metric, name, s, now, zone, 0)
    if current is None:
        return f"I have not received a current {_of(name, 'reading')}, so I cannot compare it. {past}"
    if current["status"] != "fresh" or current["value"] is None:
        return f"{readings(current)} So I cannot compare it as a current reading. {past}"
    if not s.count:
        return f"{readings(current)} {past} So I cannot compare it."
    d = current["value"] - _stat_value(statistic, s)
    same = number(abs(d)) == "0"
    verdict = "That is about the same as now." if same else f"It is {difference(metric, d)} {'higher' if d > 0 else 'lower'} now."
    return f"{readings(current)} {past} {verdict}"


def _plants(statistic: str, result, now: float, zone, current: dict[int, dict] | None) -> str:
    """Every plant on its own, never one average of different plants."""
    w, metric = result.window, "soil_moisture"
    label = _period_label(w)
    if not result.plants:
        return f"No soil moisture readings were recorded {label}."
    if result.request.compare != "none" or statistic in ("trend", "summary", "count"):
        lines = []
        for plant, s in result.plants:
            name = f"soil moisture for plant {plant}"
            if result.request.compare == "previous_period":
                earlier = (result.earlier_plants or {}).get(plant)
                from .history import SensorStats, previous
                lines.append(_compare_previous(statistic, metric, name, s, earlier or SensorStats(previous(w, zone)), result.store_interval))
            elif result.request.compare == "now":
                lines.append(_compare_now(statistic, metric, name, s, (current or {}).get(plant), now, zone))
            else:
                lines.append(_sensor(statistic, metric, name, s, now, zone, result.store_interval))
        return " ".join(lines)
    word = {"average": "average", "minimum": "lowest", "maximum": "highest", "range": "range of the", "latest": "last"}[statistic]
    values = [(plant, _stat_value(statistic, s), s) for plant, s in result.plants]
    shown = []
    for plant, value, s in values:
        text = difference(metric, value) if statistic == "range" else amount(metric, value)
        if statistic == "latest":
            text += f" ({at(s.latest[0], now, zone)})"
        shown.append(f"plant {plant} {text}")
    head = f"{_capital(label)}, the {word} recorded soil moisture of each plant: {join(shown)}."
    if statistic in ("minimum", "maximum") and len(values) > 1:
        best = (min if statistic == "minimum" else max)(v for _, v, _ in values)
        which = [str(p) for p, v, _ in values if v == best]
        who = f"Plant {which[0]} had" if len(which) == 1 else f"Plants {join(which)} had"
        head += f" {who} the {word} ({amount(metric, best)})."
    notes = [f"plant {p}" for p, s in result.plants if s.count > 1 and s.coverage and s.coverage.gaps]
    if notes:
        head += f" Some parts of the period have no recorded data for {join(notes)}."
    if any(s.count == 1 for _, s in result.plants):
        head += f" Only one reading was saved for {join([f'plant {p}' for p, s in result.plants if s.count == 1])}."
    return head


def _alert_name(metric: str) -> tuple[str, str]:
    return {
        "alerts": ("alert", "alerts"), "fire_alerts": ("fire alert", "fire alerts"),
        "critical_alerts": ("critical alert", "critical alerts"), "mold_alerts": ("mold warning", "mold warnings"),
        "plant_alerts": ("dry plant warning", "dry plant warnings"),
        "intrusion_alerts": ("intruder or unknown person alert", "intruder or unknown person alerts"),
        "door_alerts": ("failed door attempts alert", "failed door attempts alerts"),
    }[metric]


def _events(statistic: str, result, now: float, zone) -> str:
    s, metric, label = result.stats, result.request.metric, _period_label(result.window)
    if metric == "door_access":
        if not s.count:
            return f"No door access events were recorded {label}."
        parts = [f"{_capital(count(s.successful, 'successful door access event'))} and {count(s.failed, 'failed attempt')} "
                 f"{'was' if s.count == 1 else 'were'} recorded {label}."]
        if statistic in ("latest", "summary"):
            if s.latest["success_ts"] is not None:
                parts.append(f"The last successful one was {at(s.latest['success_ts'], now, zone)}.")
            if s.latest["failed_ts"] is not None:
                parts.append(f"The last failed one was {at(s.latest['failed_ts'], now, zone)}.")
        if result.earlier is not None:
            e = result.earlier
            parts.append(f"{_capital(_period_label(e.window))}: {count(e.successful, 'successful event')} and {count(e.failed, 'failed attempt')}.")
        parts.append(ACCESS_MEANING)
        return " ".join(parts)
    one, many = _alert_name(metric)
    if not s.count:
        text = f"No {many} were recorded {label}. {NO_ALERT_PROOF}"
        if result.earlier is not None:
            text += f" {_capital(_period_label(result.earlier.window))} there {'was' if result.earlier.count == 1 else 'were'} {count(result.earlier.count, one, many)}."
        return text
    parts = [f"{_capital(count(s.count, one, many))} {'was' if s.count == 1 else 'were'} recorded {label}"]
    if metric != "critical_alerts" and s.critical:
        parts[0] += ", and it was critical" if s.count == 1 else f", {s.critical} of them critical"
    parts[0] += "."
    if metric == "alerts" and statistic in ("count", "summary") and s.types:
        parts.append(f"By kind: {join([f'{ALERT_TYPES.get(t, t.replace(chr(95), chr(32)))} ({n})' for t, n in s.types])}.")
    if statistic in ("latest", "summary"):
        latest = s.latest
        state = "It has been acknowledged." if latest["acknowledged"] else "It is still open."
        parts.append(f"The last one was {at(latest['ts'], now, zone)}: {_sentence(latest['message'])} {state}")
    elif s.still_open:
        parts.append(f"{s.still_open} of {'it is' if s.count == 1 else 'them are'} still open.")
    if result.earlier is not None:
        e = result.earlier
        parts.append(f"{_capital(_period_label(e.window))} there {'was' if e.count == 1 else 'were'} {count(e.count, one, many)}.")
        if result.window.open and result.window.calendar:
            parts.append("Today is not over yet, so this can still change.")
    return " ".join(parts)


def history(result, now: float, zone, current=None, fire: dict | None = None) -> str:
    """The answer to a history question. current: the reading now (compare now), from the same house tools as always;
    for every plant, {plant: reading}. fire: the fire and gas status now: a danger is always said first."""
    request, statistic = result.request, result.request.statistic
    parts = _dangers(fire) if fire else []
    if request.metric in HISTORY_NAMES and request.metric == "soil_moisture" and request.plant == "all":
        parts.append(_plants(statistic, result, now, zone, current))
    elif request.metric in HISTORY_NAMES:
        metric = request.metric
        name = f"soil moisture for plant {request.plant}" if metric == "soil_moisture" else HISTORY_NAMES[metric]
        if metric == "soil_moisture" and not result.plant_known:
            parts.append(f"I have no saved soil moisture readings for plant {request.plant} at all.")
        elif request.compare == "previous_period":
            parts.append(_compare_previous(statistic, metric, name, result.stats, result.earlier, result.store_interval))
        elif request.compare == "now":
            parts.append(_compare_now(statistic, metric, name, result.stats, current, now, zone))
        else:
            parts.append(_sensor(statistic, metric, name, result.stats, now, zone, result.store_interval))
    else:
        parts.append(_events(statistic, result, now, zone))
    if result.defaulted:
        parts.append(f"You did not name a period, so I used {_period_label(result.window).removeprefix('in ')}.")
    return " ".join(parts)


def history_limit(reason: str, fire: dict | None = None) -> str:
    return " ".join([*(_dangers(fire) if fire else []), HISTORY_LIMITS[reason]])


def period_clarification(suggestions: list[str]) -> str:
    """Which period. Without a conversation the user asks again in full; with one, a short answer is enough (Stage 2.3.7:
    jarvis.run then adds SHORT_ANSWER_HINT)."""
    return (f"Which period do you mean? I can answer for {HISTORY_PERIODS}. Try asking "
            f"{join([f'\"{s}\"' for s in suggestions], 'or')}")


# "Will mold grow?" (Stage 2.3.6): the mold risk now, never a prediction.
MOLD_NO_PREDICTION = ("I cannot predict whether mold will grow. This is the risk from the latest readings: mold needs damp, "
                      "warm air for a long time.")


def danger_first(fire: dict | None) -> str:
    """A fire or gas danger now, said before any answer about the past. Empty when there is none."""
    return " ".join(_dangers(fire)) if fire else ""


# ---------------------------------------------------------------- conversation memory (Stage 2.3.7, docs/JARVIS_MEMORY.md)
_WHOLE_QUESTION = 'Please ask the whole question, such as "What was the average temperature yesterday?"'
CONTEXT_MISSING = {
    # nothing usable is remembered, or the follow-up does not say clearly what it is about: never a guess
    "unclear": f"I am not sure what that refers to. {_WHOLE_QUESTION}",
    # the app's conversation is not known here: forgotten after 15 minutes without a question, a restart, another server
    "forgotten": "I no longer remember what we were talking about. I forget a conversation after 15 minutes without a "
                 f"question, and when the server restarts. {_WHOLE_QUESTION}",
}
# Memory only helps to answer questions. A sentence that would act on "it" or "them" is never carried out.
CONTEXT_ACTION = ("I only use our conversation to answer questions, never to control anything, so I have not done anything. "
                  "To control something, give me one exact command, such as {example}.")
# Added to a question back when the app keeps a conversation, so a short answer is enough.
SHORT_ANSWER_HINT = {
    "period": ' You can also just say the period, such as "yesterday".',
    "device": " You can also just name the device.",
    "options": " You can also just answer with one of them.",
}


def context_action(device: str | None, on: bool | None) -> str:
    if device in DEVICES and on is not None:
        example = f'"turn {"on" if on else "off"} the {DEVICES[device]}"'
    elif device in DEVICES:
        example = f'"turn off the {DEVICES[device]}"'
    else:
        example = '"turn off the fan" or "lock the door"'
    return CONTEXT_ACTION.format(example=example)


# ---------------------------------------------------------------- commands to confirm (Stage 2.3.8, docs/JARVIS_COMMANDS.md)
NOTHING_TO_CONFIRM = "There is nothing waiting for a yes or no, so I have not done anything."
PROPOSAL_CANCELLED = "Okay, I have not done anything."
PROPOSAL_EXPIRED = "That request was more than 30 seconds ago, so I have not done anything. Please say the command again."


def proposal_question(why: str, action: str, exact: str, seconds: float) -> str:
    return f'{why}Do you want me to {action}? Say "yes" within {int(seconds)} seconds to confirm, or "no".'


# ---------------------------------------------------------------- small talk (Stage 2.5)
# Short and friendly. Never "everything is fine": only a real question to the house can say how it is.
SMALL_TALK = {
    "greeting": "Hello! I'm Jarvis. Ask me about the house, or give me a command.",
    "how_are_you": "I'm working well, thanks for asking. How can I help with the house?",
    "afternoon": "Good afternoon! How can I help?",
    "evening": "Good evening! How can I help?",
    "night": "Good night! Alerts will still reach the app while you sleep.",
    "thanks": "You're welcome!",
    "who": "I'm Jarvis, the assistant of this smart home. I can tell you about the sensors and the saved history, and "
           "switch devices when you ask. I never unlock the door.",
    "bye": "Goodbye! I'm here whenever you need me.",
}


def small_talk(key: str, now: float, zone) -> str:
    """The reply to a bit of small talk. "Good morning" in the evening gets the right greeting back."""
    from datetime import datetime

    if key == "morning":
        hour = datetime.fromtimestamp(now, zone).hour
        return "Good morning! How can I help?" if hour < 12 else \
            "Good morning! (It's already " + ("afternoon" if hour < 18 else "evening") + " here.) How can I help?"
    return SMALL_TALK[key]


# ---------------------------------------------------------------- what is SPOKEN (Stage 2.5)
# The screen always shows the whole answer. Speech is shorter: the details a listener does not need are left out, and at
# most SPOKEN_SENTENCES sentences are said. Anything about a danger, fire, gas or the alarm is always said in full.
SPOKEN_SENTENCES, SPOKEN_CHARS = 3, 260
SPOKEN_IN_FULL = re.compile(r"\b(?:danger|fire|flame|gas|smoke|critical|alarm|intruder|outdated|cannot unlock)\b", re.I)
SPOKEN_LEFT_OUT = re.compile(
    r"^(?:It was last updated (?:just now|1 second ago|\d+ seconds ago)\.|That value was recorded \d+ times.*|"
    r"Try asking .*|This report cannot show .*|That does not prove that nothing happened.*)$"
)


def spoken(text: str) -> str:
    if SPOKEN_IN_FULL.search(text):
        return text
    sentences = [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\"(])", text.strip()) if not SPOKEN_LEFT_OUT.match(s)]
    said: list[str] = []
    for s in sentences:
        if said and (len(said) >= SPOKEN_SENTENCES or len(" ".join([*said, s])) > SPOKEN_CHARS):
            break
        said.append(s)
    return " ".join(said) or text


# ---------------------------------------------------------------- what needs attention (Stage 2.5 fix)
# "Is anything unusual that needs my attention?", "what should I deal with first?": the house's own facts, most important
# first, each with what would help. Only facts from the house tools; a suggestion is words only (JARVIS never acts on it).
# These ranges only decide what to MENTION as unusual. They are not alarm limits, and change no warning.
UNUSUAL = {"temperature": (16.0, 30.0), "humidity": (25.0, 75.0), "air_quality": (50.0, 101.0)}
NOTHING_UNUSUAL = ("I found nothing unusual in the latest readings: no danger, no open warnings, no dry plants, and the "
                   "temperature, humidity and air quality are in the usual range. That does not prove that nothing is "
                   "wrong: not every problem has a sensor.")


def attention(house: dict) -> str:
    fire, alerts, env = house["fire_and_gas"], house["alerts"], house["environment"]
    dangers = _dangers(fire)
    items: list[str] = [*dangers, *_critical(alerts)]  # a danger is always the very first words
    connected = house["connectivity"]["mqtt"]["status"] == "connected"
    if not connected:
        items.append(f"{NO_BROKER[0].upper()}{NO_BROKER[1:]}, so I cannot check the sensors, devices or door now.")
    readings, risk = env["readings"], env["mold"]
    if risk["status"] == "risk":
        items.append(f"{_mold_risk(risk)} Switching on the fan or opening a window helps.")
    dry = [p for p in house["plants"]["plants"] if p["status"] == "fresh" and p["below_dry_limit"]]
    if dry:
        which = join([f"plant {p['plant']} ({p['value']:g}%)" for p in dry])
        items.append(f"{'A plant is' if len(dry) == 1 else 'Some plants are'} dry: {which}. Say \"water the plants\" to water them.")
    stale = [HISTORY_NAMES[n] for n in UNUSUAL if connected and readings.get(n) and readings[n]["status"] != "fresh"]
    for name, (low, high) in UNUSUAL.items():
        r = readings.get(name)
        if not r or r["status"] != "fresh" or r["value"] is None:
            continue
        v = r["value"]
        if name == "temperature" and v > high:
            items.append(f"It is warm: {v:g}°C. The fan can help.")
        elif name == "temperature" and v < low:
            items.append(f"It is cold: {v:g}°C. The heater can help.")
        elif name == "humidity" and v > high and risk["status"] != "risk":
            items.append(f"The humidity is high: {v:g}%. The fan can help, and it prevents mold.")
        elif name == "humidity" and v < low:
            items.append(f"The air is dry: {v:g}% humidity. The humidifier can help.")
        elif name == "air_quality" and v < low:
            items.append(f"The air quality is poor: {v:g} out of 100. Airing the room helps.")
    door_now = house["door"]
    if connected and door_now["status"] == "reported" and door_now["state"] == "unlocked":
        items.append("The front door is unlocked. Say \"lock the door\" to lock it.")
    items += _boards([b for b in house["connectivity"]["boards"] if b["status"] in ("offline", "conflicting")]) if connected else []
    if stale:
        items.append(f"I have no current {join(stale, 'or')} reading: the last one is outdated or missing.")
    warnings = [t for t in alerts["types"] if t["severity"] == "warning"]
    if warnings:
        n = sum(t["count"] for t in warnings)
        kinds = join([f"{t['count']} {ALERT_TYPES.get(t['type'], t['type'].replace('_', ' '))}" for t in warnings])
        items.append(f"There {'is' if n == 1 else 'are'} {count(n, 'open warning')} ({kinds}). You can review and acknowledge "
                     "them on the Alerts screen.")
    if not house["security"]["armed"]:
        items.append("Security is not armed (needed only when nobody is home).")
    limits = _limits(house["unconfirmed"], alerts, dangers)  # never a promise that the house is safe
    serious = [i for i in items if not i.startswith("Security is not armed")]
    uncertain = [line for line in limits if line.startswith("I cannot confirm")]  # not the general "cannot prove" line
    if not serious and not uncertain:
        return NOTHING_UNUSUAL + (" Security is not armed." if not house["security"]["armed"] else "")
    return " ".join([*items, *limits])
