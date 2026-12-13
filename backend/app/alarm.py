"""When the alarm sounds by itself, and when it may be silenced. This is the only place with these rules.

Hub.set_actuator checks the silence rules just before it sends anything that stops the buzzer. JARVIS, the Silence alarm
button and every direct request go through there, so none of them can skip the rules. There is no override.

Everything has to be confirmed as safe. Anything missing, old or unexpected means no. This is a student project, not a
certified alarm: these rules can stop a mistake, but they cannot prove that the house is safe.
"""
import logging

from .house_tools import DEVICE_BOARDS, SENSOR_BOARD, HouseTools

log = logging.getLogger("home.alarm")

# The board with the flame and gas sensors, and the one with the buzzer.
NEEDED_BOARDS = tuple(dict.fromkeys(board for board in (SENSOR_BOARD, DEVICE_BOARDS["buzzer"]) if board))

# The buzzer on the door board is the house alarm (component list: "Alarm for intruders, fire and mold risk").
# The board stops it by itself after this long at most (BUZZER_MAX_S in firmware/door-node/door_core.h).
ALARM_SECONDS = 600
# A mold risk is a warning, not an emergency: a short beep.
WARNING_BEEP_SECONDS = 5


def alarm_to_sound(alerts: list, tools: HouseTools, alarm_may_be_sounding: bool) -> dict | None:
    """The buzzer command for alerts that were just raised by a LIVE message from the house, or None.

    The Hub never calls this for a message that the broker had stored, so an old reading cannot sound anything.

    Every critical alert sounds the alarm: a possible fire (flame sensor, gas sensor or camera), an unknown person while
    security is armed, and failed door attempts while armed. Each new critical alert sounds it again. It stops after
    ALARM_SECONDS, or when it is silenced, which the rules below only allow once everything is safe again.

    A new mold-risk warning gives a short beep, but only if nothing louder can be sounding: the board stops the buzzer
    at the end of the LAST "on" it was given, so a short beep during the alarm would end the alarm early.
    """
    if any(alert.severity == "critical" for alert in alerts):
        return {"action": "on", "seconds": ALARM_SECONDS}
    if not any(alert.type == "mold_risk" and alert.severity == "warning" for alert in alerts):
        return None
    buzzer = tools.get_device_status()["devices"]["buzzer"]
    fire = tools.get_fire_and_gas_status()
    try:
        critical = tools.get_open_alerts()["critical"]
    except Exception:
        log.exception("Could not check the open alerts, so the mold beep was not sounded")
        return None
    if alarm_may_be_sounding or buzzer["state"] == "on" or buzzer["pending_command"] or critical \
            or fire["flame"]["danger"] or fire["gas"]["danger"]:
        log.info("Mold risk: no beep, because the alarm is or may be sounding")
        return None
    return {"action": "on", "seconds": WARNING_BEEP_SECONDS}


def silence_problems(tools: HouseTools) -> list[dict[str, str]]:
    """Every reason not to silence the alarm, with the most important first. It may only be silenced if there are none."""
    fire, connections = tools.get_fire_and_gas_status(), tools.get_connectivity_status()
    problems = []

    def add(code: str, message: str) -> None:
        problems.append({"code": code, "message": message})

    if fire["flame"]["danger"] or fire["gas"]["danger"]:  # an old danger is still a danger
        add("danger", "The last flame or gas reading shows danger.")

    try:
        critical = tools.get_open_alerts()["critical"]
    except Exception:
        log.exception("Could not check the open alerts")
        add("alerts_unavailable", "The open alerts could not be checked.")
    else:
        if critical == 1:
            add("critical_alert", "There is an open critical alert. Check the house, then press Got it on the alert in the app.")
        elif critical:
            add("critical_alert", f"There are {critical} open critical alerts. Check the house, then press Got it on each one in the app.")

    if fire["storage"] != "ok":
        add("storage", "The server could not save or load the last fire and gas danger, so it cannot be trusted.")

    unreliable = [name for name in ("flame", "gas") if fire[name]["status"] != "fresh"]
    if unreliable:
        add("sensors", f"There is no reliable new reading from the {' and '.join(unreliable)} sensor{'s' if len(unreliable) > 1 else ''}.")

    if connections["mqtt"]["status"] != "connected":
        add("mqtt", "The server has lost its connection to the house.")
    else:
        status = {board["board"]: board["status"] for board in connections["boards"]}
        unconfirmed = [board for board in NEEDED_BOARDS if status.get(board) != "online"]
        if unconfirmed:
            names = " and the ".join(f"{board} board" for board in unconfirmed)
            add("boards", f"The {names} {'are' if len(unconfirmed) > 1 else 'is'} not confirmed as connected.")
    return problems
