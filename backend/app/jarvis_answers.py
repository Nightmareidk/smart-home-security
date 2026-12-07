"""The words of JARVIS's answers about the house right now.

Each function takes facts from house_tools.py and returns a sentence. Nothing here can look up or change anything,
so the facts and the words can be tested separately. The voice program reads these answers aloud, so they are
plain sentences, with the most important one first.
"""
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
