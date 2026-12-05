import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .models import ACTUATORS

# The climate sensors, with the lowest and highest value each one can have.
CLIMATE = {"temp_c": (-40, 85), "humidity": (0, 100), "iaq": (0, 100), "pressure_hpa": (300, 1100)}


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
    steady: float = 0.0  # when it arrived, on a clock that nobody can change (HomeState.steady). Only for this run


@dataclass(frozen=True)
class Pending:
    """A command that was sent, but that the board has not answered with a new report."""

    action: str
    at: float
    steady: float = 0.0  # when it was sent, on the clock that nobody can change


@dataclass(frozen=True)
class MqttLink:
    """The server's own connection to the broker. It says nothing about the boards."""

    connected: bool = False
    since: float | None = None  # when it last connected or disconnected
    connection: int = 0  # goes up by one each time it connects
    refused: str | None = None  # why the broker refused the server's login, if it did


@dataclass
class HomeState:
    """What the house looks like right now. Only the newest values are kept here."""

    env: dict = field(default_factory=dict)  # the last known value of each climate sensor. "ts" is when any of them arrived
    env_fresh: dict[str, float] = field(default_factory=dict)  # only the valid readings in the latest climate message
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
    mold_since: float | None = None  # when the air was first measured as damp and warm, with no gap since (Hub.steady)
    mold_seconds: float = 0.0  # how long it has been measured like that
    mold_risk: bool = False  # there was a warning, and no reading has shown that the risk is over
    updated_at: float = 0.0

    # Facts about the values above, for house_tools.py. They use the same names as the saved readings ("temp_c",
    # "soil_1"), and also "flame", "gas_level", "door", "actuator/<name>" and "node/<name>".
    reports: dict[str, Report] = field(default_factory=dict)
    invalid: set[str] = field(default_factory=set)  # the newest report had a value that cannot be right
    pending: dict[str, Pending] = field(default_factory=dict)
    refused: dict[str, Pending] = field(default_factory=dict)  # commands the broker refused, so they never reached a board
    mqtt: MqttLink = field(default_factory=MqttLink)
    report_count: int = 0
    # A clock that only moves forward, for how old something is. The Hub sets it. It means nothing after a restart.
    steady: Callable[[], float] = time.monotonic
    # Flame or gas dangers that were saved before the server restarted, and when they were seen. A new live reading of
    # that sensor removes it. Until then it is a last known danger, never a current reading.
    restored: dict[str, float] = field(default_factory=dict)
    danger_storage_failed: bool = False  # a danger could not be saved or loaded, so the saved state cannot be trusted

    def _reported(self, key: str, now: float, retained: bool) -> None:
        self.report_count += 1
        self.reports[key] = Report(None if retained else now, self.report_count, self.mqtt.connection, self.steady())
        self.invalid.discard(key)
        if not retained:  # a stored message was sent earlier, so it cannot be the answer to a command
            self.pending.pop(key, None)
            self.refused.pop(key, None)
            self.restored.pop(key, None)

    def _check(self, key: str, given: Any, value: Any) -> None:
        """Remember if a value was sent that cannot be used. It stays invalid until that sensor sends a valid value:
        leaving it out of the next message proves nothing, and neither does a stored message."""
        if given is not None and value is None:
            self.invalid.add(key)

    def restore(self, key: str, value: Any, at: float) -> None:
        """A danger that was saved before the server restarted. Its time is the normal clock's, so it is only shown."""
        self.fire[key] = value
        self.report_count += 1
        self.reports[key] = Report(None, self.report_count, self.mqtt.connection, self.steady())
        self.restored[key] = at

    # Each apply_* returns True when the data was accepted, so bad messages can be ignored.
    #
    # "retained" means that the broker had stored the message and sent it again when the server connected, so it can
    # be old. The boards only let the broker store device, door and board states. If a sensor reading is stored by
    # mistake, it is only used while there is nothing newer, and it never replaces a reading that arrived live.

    def apply_env(self, data: dict, now: float, retained: bool = False) -> bool:
        """Each sensor is separate. One that is left out or not valid keeps its last value and time."""
        self.env_fresh = {}
        accepted = False
        for key, limits in CLIMATE.items():
            if retained and (key in self.env or key in self.invalid):
                continue
            value = _num(data.get(key), *limits)
            if value is not None:
                self.env[key] = value
                self._reported(key, now, retained)
                if not retained:
                    self.env_fresh[key] = value
                accepted = True
            elif data.get(key) is not None:
                # It stays invalid until it sends a valid value. Leaving it out of the next message proves nothing.
                self.invalid.add(key)
        if self.env_fresh:
            self.env["ts"] = now
        if accepted:
            self.updated_at = now
        return accepted

    def apply_soil(self, data: dict, now: float, retained: bool = False) -> bool:
        self.soil_fresh = {}
        plants = data.get("plants")
        if not isinstance(plants, list):
            # Nobody can tell which plant this was about, so none of them can be trusted until each one reports again.
            self.invalid.update(["soil", *(f"soil_{pid}" for pid in self.soil)])
            return False
        self.invalid.discard("soil")
        accepted = False
        for p in plants[:16]:
            if not isinstance(p, dict):
                continue
            pid = p.get("id")
            if not isinstance(pid, int) or isinstance(pid, bool) or not 0 <= pid < 100:
                continue
            if retained and (pid in self.soil or f"soil_{pid}" in self.invalid):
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
            if retained and (key in self.fire or key in self.invalid):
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
                "building_seconds": round(self.mold_seconds, 1),
            },
            "last_camera": self.last_camera,
            "ts": now,
        }
