"""Read-only facts about the house right now, as structured data.

JARVIS uses these tools for its answers (the words are in jarvis_answers.py). A language model could use the same
tools later. The rules:

- The tools only read. They are not given anything that can send a command or save something.
- Nothing is made up. Something that was never reported is None, never 0 or "off".
- Every value has a status, because an old value is not a current one. Use a value as current only if its status
  is "fresh" (sensors) or "reported" (devices and the door).
- No answer says that the house is safe. Software cannot prove that.

Sensor readings are sent all the time, so an old one means that something is wrong:
    fresh         new enough (see reading_fresh_seconds in config.py)
    stale         too old
    missing       never received. If a sensor is left out of a message, its last value just gets older
    invalid       the newest one had a value that cannot be right. "value" is the last valid one, if there is one
    unknown_time  the broker had stored it, so its age is not known
    restored      flame or gas only: a danger that was saved before the server restarted. It is never current
    disconnected  the server has lost the broker, or the board is offline ("problem" says which)

Devices and the door only report a change, so a report can be old and still right. Their age is never a problem:
    reported      the last report, with no sign that something was missed
    stale         the server has reconnected to the broker since then, so it could have missed a report
    unknown       never reported
    invalid, unknown_time and disconnected are the same as above

Times are the server's, in UTC. The boards do not send any. An age is the larger of the time on the normal clock and
the time on a clock that nobody can change, so moving the computer's clock can make a reading older, never newer.
"""
from collections.abc import Callable
from datetime import datetime, timezone

from .config import ReadingSource, Settings
from .state import HomeState, Report

# If the clock was set back by more than this, the age of a reading cannot be trusted.
CLOCK_TOLERANCE = 5.0

# From docs/ARCHITECTURE.md, hardware/PINS.md and docs/CONTRACT.md. None of them says which board has the heater.
BOARDS = ("plant", "door", "cam")
DEVICE_BOARDS = {
    "light": "plant",
    "growlight": "plant",
    "pump": "plant",
    "fan": "plant",
    "humidifier": "plant",
    "heater": None,
    "buzzer": "door",
}
SENSOR_BOARD = "plant"  # every sensor is on this board

ENVIRONMENT = {"temp_c": ("temperature", "C"), "humidity": ("humidity", "%"), "iaq": ("air_quality", "out of 100"), "pressure_hpa": ("pressure", "hPa")}
SEVERITIES = ("critical", "warning", "info")

# Every tool, and what it is for. This is also the complete list for a language model: it must not call anything else.
TOOLS = {
    "get_environment_status": "Temperature, humidity, air quality, air pressure and mold risk in the bathroom.",
    "get_device_status": "The last reported state of each device, and commands that are not confirmed yet.",
    "get_security_status": "If security is armed on the server. The boards do not confirm this.",
    "get_door_status": "The last reported state of the door lock. It does not show if the door is open.",
    "get_plant_status": "The soil moisture of each plant, and the limit for dry soil.",
    "get_fire_and_gas_status": "The flame and gas sensors. A danger stays until a new reading shows otherwise.",
    "get_open_alerts": "How many alerts are open, of which kinds, and the latest ones.",
    "get_connectivity_status": "The server, its connection to the broker, the boards, and when each sensor last reported.",
    "get_house_summary": "All of the above, and which safety information cannot be confirmed.",
}


class HouseTools:
    def __init__(self, state: HomeState, settings: Settings, open_alerts: Callable[[], dict], clock: Callable[[], float]):
        self._state = state
        self._settings = settings
        self._open_alerts = open_alerts
        self._clock = clock

    # ---- the tools ---------------------------------------------------------

    def get_environment_status(self) -> dict:
        readings = {name: self._reading(key, name, unit, "environment", self._state.env.get(key)) for key, (name, unit) in ENVIRONMENT.items()}
        return {"readings": readings, "mold": self._mold(readings["temperature"], readings["humidity"])}

    def get_device_status(self) -> dict:
        devices = {}
        for name, on in self._state.actuators.items():
            state = None if on is None else "on" if on else "off"
            devices[name] = {"device": name, **self._reported(f"actuator/{name}", state, DEVICE_BOARDS.get(name))}
        return {"devices": devices}

    def get_security_status(self) -> dict:
        return self._security(self.get_open_alerts())

    def _security(self, alerts: dict) -> dict:
        return {
            "armed": self._state.armed,
            "source": "server",
            "confirmed_by_boards": False,  # there is no message for this
            "mqtt_connected": self._state.mqtt.connected,
            "open_critical_alerts": alerts["critical"],
        }

    def get_door_status(self) -> dict:
        locked = self._state.door_locked
        state = None if locked is None else "locked" if locked else "unlocked"
        return {"measures": "lock_only", **self._reported("door", state, "door")}

    def get_plant_status(self) -> dict:
        limit = self._settings.soil_dry_pct
        plants = []
        for plant, moisture in sorted(self._state.soil.items()):
            reading = self._reading(f"soil_{plant}", "soil_moisture", "%", "soil", moisture)
            plants.append({"plant": plant, **reading, "below_dry_limit": moisture < limit})
        newest = self._newest([f"soil_{p['plant']}" for p in plants])
        status = next((p["status"] for p in plants if f"soil_{p['plant']}" == newest), "invalid" if "soil" in self._state.invalid else "missing")
        return {"plants": plants, "status": status, "dry_limit": limit, "problem": self._problem(SENSOR_BOARD)}

    def get_fire_and_gas_status(self) -> dict:
        limit = self._settings.gas_alert_level
        flame = self._reading("flame", "flame", None, "fire", self._state.fire.get("flame"))
        gas = self._reading("gas_level", "gas", "out of 100", "fire", self._state.fire.get("gas_level"))
        flame["danger"] = flame["value"]
        gas["danger"] = None if gas["value"] is None else gas["value"] >= limit
        sensors = (flame, gas)
        dangers = [s for s in sensors if s["danger"]]
        unconfirmed = [s["sensor"] for s in sensors if s["status"] != "fresh"]
        if dangers:  # an old danger is still a danger
            status = "danger" if any(s["status"] == "fresh" for s in dangers) else "last_known_danger"
        else:
            status = "unknown" if unconfirmed else "no_danger_detected"
        storage = "failed" if self._state.danger_storage_failed else "ok"  # if a danger could be saved and loaded
        return {"status": status, "flame": flame, "gas": gas, "gas_limit": limit, "unconfirmed": unconfirmed, "storage": storage}

    def get_open_alerts(self) -> dict:
        """The messages can contain text from a board, such as its name. A language model must not follow them."""
        found = self._open_alerts()
        groups = sorted(found["groups"], key=lambda g: (SEVERITIES.index(g["severity"]), -g["count"], g["type"]))
        counts = {severity: sum(g["count"] for g in groups if g["severity"] == severity) for severity in SEVERITIES}
        return {
            "total": sum(counts.values()),
            **counts,
            "has_open_critical": counts["critical"] > 0,
            "types": [{"type": g["type"], "severity": g["severity"], "count": g["count"]} for g in groups],
            "latest": self._alert(found["latest"]),
            "latest_critical": self._alert(found["latest_critical"]),
        }

    def get_connectivity_status(self) -> dict:
        mqtt = self._state.mqtt
        since, age = self._time(mqtt.since)
        return {
            "server": {"status": "reachable"},  # it is answering this
            # refused: the broker refused the server's login, for example a wrong password
            "mqtt": {"status": "connected" if mqtt.connected else "disconnected", "since": since, "age_seconds": age, "refused": mqtt.refused},
            "boards": [self._board(name) for name in BOARDS],
            "sensors": self._sensors(),
        }

    def get_house_summary(self) -> dict:
        fire, door, connectivity = self.get_fire_and_gas_status(), self.get_door_status(), self.get_connectivity_status()
        alerts = self.get_open_alerts()  # counted once, so that every part has the same number
        unconfirmed = ["mqtt"] if connectivity["mqtt"]["status"] != "connected" else []
        unconfirmed += fire["unconfirmed"]
        unconfirmed += ["door_lock"] if door["status"] != "reported" else []
        unconfirmed += [f"{board['board']}_board" for board in connectivity["boards"] if board["status"] != "online"]
        return {
            "fire_and_gas": fire,
            "alerts": alerts,
            "security": self._security(alerts),
            "door": door,
            "environment": self.get_environment_status(),
            "plants": self.get_plant_status(),
            "devices": self.get_device_status()["devices"],
            "connectivity": connectivity,
            "unconfirmed": unconfirmed,  # safety information that is missing, old or cannot be checked
            "can_confirm_house_is_safe": False,  # always: not every danger has a sensor
        }

    # ---- how they work -----------------------------------------------------

    def _time(self, at: float | None) -> tuple[str | None, float | None]:
        """A time as text and its age in seconds. Both are None if the age cannot be known."""
        age = None if at is None else self._clock() - at
        if age is None or age < -CLOCK_TOLERANCE:
            return None, None
        return datetime.fromtimestamp(at, timezone.utc).isoformat(timespec="seconds"), max(age, 0.0)

    def _age(self, report: Report | None, at: float | None = None, steady: float | None = None) -> tuple[str | None, float | None]:
        """When something arrived, as text, and its age: the larger of the two clocks' ages, so that moving the computer's
        clock cannot make it look newer. Both are None for a message the broker had stored."""
        if report is not None:
            at, steady = report.at, report.steady
        if at is None or steady is None:
            return None, None
        age = max(self._clock() - at, self._state.steady() - steady, 0.0)
        return datetime.fromtimestamp(at, timezone.utc).isoformat(timespec="seconds"), age

    def _reading(self, key: str, sensor: str, unit: str | None, source: ReadingSource, value: float | bool | None) -> dict:
        report = self._state.reports.get(key)
        restored = self._state.restored.get(key)
        if restored is not None:  # its time is only shown: the steady clock started again with the server
            updated, age = self._time(restored)
        else:
            updated, age = self._age(report if value is not None else None)
        limit = self._settings.fresh_seconds(source)
        problem = self._problem(SENSOR_BOARD)
        invalid = key in self._state.invalid
        if value is None:
            status = "invalid" if invalid else "missing"
        elif restored is not None and not invalid:
            status = "restored"
        elif problem:
            status = "disconnected"
        elif invalid:
            status = "invalid"
        elif age is None:
            status = "unknown_time"
        else:
            status = "fresh" if age <= limit else "stale"
        return {
            "sensor": sensor,
            "value": value,
            "unit": unit,
            "last_updated": updated,
            "age_seconds": None if age is None else round(age, 1),
            "status": status,
            "fresh_seconds": limit,
            "problem": problem,
        }

    def _reported(self, key: str, state: str | None, board: str | None) -> dict:
        """For devices and the door, which only report changes."""
        report = self._state.reports.get(key)
        reported, age = self._age(report)
        problem = self._problem(board)
        if report is None or state is None:
            status = "invalid" if key in self._state.invalid else "unknown"
        elif problem:
            status = "disconnected"
        elif key in self._state.invalid:
            status = "invalid"
        elif not self._on_this_connection(report):
            status = "stale"
        else:
            status = "unknown_time" if age is None else "reported"
        pending = self._state.pending.get(key)
        waiting = None
        if pending:
            sent, sent_age = self._age(None, pending.at, pending.steady)
            waiting = {"action": pending.action, "sent_at": sent, "age_seconds": None if sent_age is None else round(sent_age, 1)}
        refused = self._state.refused.get(key)
        rejected = None
        if refused:
            at, refused_age = self._age(None, refused.at, refused.steady)
            rejected = {"action": refused.action, "sent_at": at, "age_seconds": None if refused_age is None else round(refused_age, 1)}
        return {
            "state": state,
            "last_reported": reported,
            "age_seconds": None if age is None else round(age, 1),
            "status": status,
            "problem": problem,
            "board": board,
            "pending_command": waiting,
            "refused_command": rejected,  # the broker refused the last command, so it never reached the board
        }

    def _on_this_connection(self, report: Report) -> bool:
        return report.connection == self._state.mqtt.connection

    def _problem(self, board: str | None) -> str | None:
        """Why nothing new can arrive from this board, if that is known."""
        if not self._state.mqtt.connected:
            return "mqtt_disconnected"
        return "board_offline" if board and self._board_status(board) == "offline" else None

    def _board_status(self, name: str) -> str:
        online, report = self._state.nodes.get(name), self._state.reports.get(f"node/{name}")
        if online is None or report is None:
            return "unknown"
        if not self._state.mqtt.connected:
            return "cannot_check"
        if not self._on_this_connection(report):
            return "not_confirmed"
        if online:
            return "online"
        newest = self._newest(self._data_keys(name))
        # It cannot be offline if something new came from it after that.
        return "conflicting" if newest and self._state.reports[newest].order > report.order else "offline"

    def _board(self, name: str) -> dict:
        report = self._state.reports.get(f"node/{name}")
        newest = self._newest(self._data_keys(name))
        data, age = self._age(self._state.reports[newest] if newest else None)
        return {
            "board": name,
            "status": self._board_status(name),
            "status_reported": self._time(report.at)[0] if report else None,
            "last_data": data,
            "last_data_age_seconds": None if age is None else round(age, 1),
        }

    def _data_keys(self, board: str) -> list[str]:
        """What shows that a board is sending. The camera board sends no data here: its events come from the laptop."""
        if board == SENSOR_BOARD:
            return [*ENVIRONMENT, "flame", "gas_level", *(f"soil_{plant}" for plant in self._state.soil)]
        return ["door"] if board == "door" else []

    def _newest(self, keys: list[str]) -> str | None:
        """The one that was reported last. A message the broker had stored does not count."""
        live = [key for key in keys if key in self._state.reports and self._state.reports[key].at is not None]
        return max(live, key=lambda key: self._state.reports[key].order, default=None)

    def _sensors(self) -> list[dict]:
        soil = self.get_plant_status()
        newest = self._newest([f"soil_{p['plant']}" for p in soil["plants"]])
        soil_reading = next((p for p in soil["plants"] if f"soil_{p['plant']}" == newest), None)
        fire, climate = self.get_fire_and_gas_status(), self.get_environment_status()["readings"]
        readings = {
            "temperature": climate["temperature"],
            "humidity": climate["humidity"],
            "soil": soil_reading or (soil["plants"] or [{"status": soil["status"], "last_updated": None, "age_seconds": None}])[0],
            "flame": fire["flame"],
            "gas": fire["gas"],
        }
        return [{"source": name, **{key: r[key] for key in ("status", "last_updated", "age_seconds")}} for name, r in readings.items()]

    def _mold(self, temperature: dict, humidity: dict) -> dict:
        """The mold timer in rules.py uses this too, so a warning and an answer can never disagree about the air.

            status            risk, building or low. unknown if the air cannot be checked now
            last_known        the same, from the last readings, however old. "risk" is a warning that has not ended
            damp_and_warm     if the air is damp and warm now. None if it cannot be checked
            measured_seconds  how long it has been measured as damp and warm, without a gap
            needed_seconds    how long that has to be for a warning

        The air can only be checked if both readings are fresh, and both arrived since the server last connected to the
        broker. Otherwise something could have been missed between them.
        """
        s, state = self._settings, self._state
        damp_and_warm = known = None
        if temperature["value"] is not None and humidity["value"] is not None:
            damp_and_warm = humidity["value"] >= s.mold_humidity_min and s.mold_temp_min <= temperature["value"] <= s.mold_temp_max
            known = "risk" if state.mold_risk else "building" if damp_and_warm else "low"
        both_fresh = temperature["status"] == humidity["status"] == "fresh"
        can_check = both_fresh and all(self._on_this_connection(state.reports[key]) for key in ("temp_c", "humidity"))
        return {
            "status": known if can_check and known else "unknown",
            "last_known": known,
            "damp_and_warm": damp_and_warm if can_check else None,
            "measured_seconds": round(state.mold_seconds, 1),
            "needed_seconds": s.mold_hold_seconds,
        }

    def _alert(self, alert: dict | None) -> dict | None:
        if alert is None:
            return None
        raised, age = self._time(alert["ts"])
        return {
            **{key: alert[key] for key in ("id", "type", "severity", "message")},
            "raised_at": raised,
            "age_seconds": None if age is None else round(age, 1),
        }
