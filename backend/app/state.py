from dataclasses import dataclass, field
from typing import Any

from .models import ACTUATORS


def _num(value: Any, low: float, high: float) -> float | None:
    """Return the value as a number if it is a real number inside the range, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or not (low <= value <= high):  # NaN or out of range
        return None
    return float(value)


@dataclass(frozen=True)
class Report:
    """When something was last reported. The value itself is in HomeState."""

    at: float | None  # None for a message the broker had stored (retained): nobody knows when it was sent
    order: int  # a later report has a higher number, whatever the clock says
    connection: int  # which connection to the broker it arrived on


@dataclass(frozen=True)
class Pending:
    """A command that was sent, but that the board has not answered with a new report."""

    action: str
    at: float


@dataclass(frozen=True)
class MqttLink:
    """The server's own connection to the broker. It says nothing about the boards."""

    connected: bool = False
    since: float | None = None  # when it last connected or disconnected
    connection: int = 0  # goes up by one each time it connects


@dataclass
class HomeState:
    """What the house looks like right now. Only the newest values are kept here."""

    env: dict = field(default_factory=dict)
    soil: dict[int, float] = field(default_factory=dict)
    soil_fresh: dict[int, float] = field(default_factory=dict)  # only the valid readings in the latest soil message
    fire: dict = field(default_factory=dict)  # the last known value of each sensor: one that never reported is not here
    fire_fresh: dict = field(default_factory=dict)  # only the valid readings in the latest fire message
    door_locked: bool | None = None
    actuators: dict[str, bool | None] = field(default_factory=lambda: {n: None for n in ACTUATORS})
    armed: bool = False
    nodes: dict[str, bool] = field(default_factory=dict)
    people: dict[str, float] = field(default_factory=dict)  # name -> last seen time
    last_camera: dict | None = None
    mold_since: float | None = None
    mold_risk: bool = False
    updated_at: float = 0.0

    # Facts about the values above, for house_tools.py. They use the same names as the saved readings ("temp_c",
    # "soil_1"), and also "flame", "gas_level", "door", "actuator/<name>" and "node/<name>".
    reports: dict[str, Report] = field(default_factory=dict)
    invalid: set[str] = field(default_factory=set)  # the newest report had a value that cannot be right
    pending: dict[str, Pending] = field(default_factory=dict)
    mqtt: MqttLink = field(default_factory=MqttLink)
    report_count: int = 0

    def _reported(self, key: str, now: float, retained: bool) -> None:
        self.report_count += 1
        self.reports[key] = Report(None if retained else now, self.report_count, self.mqtt.connection)
        self.invalid.discard(key)
        if not retained:  # a stored message was sent earlier, so it cannot be the answer to a command
            self.pending.pop(key, None)

    def _check(self, key: str, given: Any, value: Any) -> None:
        """Remember if a value was sent that cannot be used. A value that was left out is missing, not invalid."""
        if given is not None and value is None:
            self.invalid.add(key)
        else:
            self.invalid.discard(key)

    # Each apply_* returns True when the data was accepted, so bad messages can be ignored.
    #
    # "retained" means that the broker had stored the message and sent it again when the server connected, so it can
    # be old. The boards only let the broker store device, door and board states. If a sensor reading is stored by
    # mistake, it is only used while there is nothing newer, and it never replaces a reading that arrived live.

    def apply_env(self, data: dict, now: float, retained: bool = False) -> bool:
        if retained and self.env:
            return True
        values = {
            "temp_c": _num(data.get("temp_c"), -40, 85),
            "humidity": _num(data.get("humidity"), 0, 100),
            "iaq": _num(data.get("iaq"), 0, 100),
            "pressure_hpa": _num(data.get("pressure_hpa"), 300, 1100),
        }
        for key, value in values.items():
            self._check(key, data.get(key), value)
        if values["temp_c"] is None or values["humidity"] is None:
            return False
        self.env = {key: value for key, value in values.items() if value is not None}
        for key in self.env:
            self._reported(key, now, retained)
        if not retained:
            self.env["ts"] = now
        self.updated_at = now
        return True

    def apply_soil(self, data: dict, now: float, retained: bool = False) -> bool:
        self.soil_fresh = {}
        plants = data.get("plants")
        if not isinstance(plants, list):
            self.invalid.add("soil")
            return False
        self.invalid.discard("soil")
        accepted = False
        for p in plants[:16]:
            if not isinstance(p, dict):
                continue
            pid = p.get("id")
            if not isinstance(pid, int) or isinstance(pid, bool) or not 0 <= pid < 100 or (retained and pid in self.soil):
                continue
            moisture = _num(p.get("moisture_pct"), 0, 100)
            self._check(f"soil_{pid}", p.get("moisture_pct"), moisture)
            if moisture is not None:
                self.soil[pid] = moisture
                self._reported(f"soil_{pid}", now, retained)
                if not retained:
                    self.soil_fresh[pid] = moisture
                accepted = True
        if accepted:
            self.updated_at = now
        return accepted

    def apply_fire(self, data: dict, now: float, retained: bool = False) -> bool:
        self.fire_fresh = {}
        flame = data.get("flame")
        values = {"flame": flame if isinstance(flame, bool) else None, "gas_level": _num(data.get("gas_level"), 0, 100)}
        for key, value in values.items():
            if retained and key in self.fire:
                continue
            self._check(key, data.get(key), value)
            if value is not None:
                self.fire_fresh[key] = value
                self._reported(key, now, retained)
        if not self.fire_fresh:
            return False
        # A sensor that is not in this message keeps its last value. Without this, a message with only the gas level
        # would turn an earlier flame into "no flame".
        self.fire = {**self.fire, **self.fire_fresh}
        if not retained:
            self.fire["ts"] = now
        self.updated_at = now
        return True

    def apply_door_state(self, data: dict, now: float, retained: bool = False) -> bool:
        locked = data.get("locked")
        if not isinstance(locked, bool):
            self.invalid.add("door")
            return False
        self.door_locked = locked
        self._reported("door", now, retained)
        self.updated_at = now
        return True

    def apply_actuator(self, name: str, data: dict, now: float, retained: bool = False) -> bool:
        on = data.get("on")
        if name not in self.actuators:
            return False
        if not isinstance(on, bool):
            self.invalid.add(f"actuator/{name}")
            return False
        self.actuators[name] = on
        self._reported(f"actuator/{name}", now, retained)
        self.updated_at = now
        return True

    def apply_node(self, name: str, data: dict, now: float, retained: bool = False) -> bool:
        online = data.get("online")
        if not isinstance(online, bool) or not (1 <= len(name) <= 24):
            return False
        self.nodes[name] = online
        self._reported(f"node/{name}", now, retained)
        self.updated_at = now
        return True

    def mark_present(self, name: str, now: float) -> None:
        self.people[name] = now
        self.updated_at = now

    def present_people(self, now: float, timeout: float) -> list[dict]:
        return [
            {"name": n, "last_seen": t, "present": now - t <= timeout}
            for n, t in sorted(self.people.items())
        ]

    def snapshot(self, now: float, present_timeout: float) -> dict:
        return {
            "env": self.env,
            "soil": [{"id": i, "moisture_pct": m} for i, m in sorted(self.soil.items())],
            "fire": self.fire,
            "door": {"locked": self.door_locked},
            "actuators": self.actuators,
            "armed": self.armed,
            "nodes": self.nodes,
            "people": self.present_people(now, present_timeout),
            "mold": {
                "risk": self.mold_risk,
                "building_seconds": round(now - self.mold_since, 1) if self.mold_since else 0,
            },
            "last_camera": self.last_camera,
            "ts": now,
        }
