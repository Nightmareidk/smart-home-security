import asyncio
import json
import logging
import time
from collections.abc import Callable
from typing import Any

from .alarm import ALARM_SECONDS, alarm_to_sound, silence_problems
from .config import Settings
from .db import Database, valid_metric
from .history import HistoryReader
from .house_tools import HouseTools
from .jarvis_answers import DEVICES
from .models import ACTUATORS, ActuatorCommand, DoorCommand, LabResult
from .rules import Alert, RuleEngine
from .state import HomeState, MqttLink, Pending, _num

log = logging.getLogger("home.hub")

MAX_PAYLOAD_BYTES = 4096
ACCESS_METHODS = {"fingerprint", "keypad", "face", "app"}
CAMERA_TYPES = {"person", "movement", "fire", "smoke", "face"}
SAVED_CLIMATE = ("temp_c", "humidity", "iaq")  # air pressure is not saved
PUMP_MAX_SECONDS = 60.0
PUMP_DEFAULT_SECONDS = 10.0
DOOR_UNLOCK_DEFAULT_SECONDS = 5.0
# The only ways the door can be opened. Never by voice, typed text or face recognition.
DOOR_WAYS_IN = "Use the app, the fingerprint sensor or the keypad."
# The fire sensors whose danger is saved, and their names in the settings table (danger.flame and danger.gas).
DANGER_SENSORS = {"flame": "flame", "gas_level": "gas"}
# Open apps get a state message at least this often, so they can tell when the messages have stopped.
HEARTBEAT_SECONDS = 10

Publish = Callable[..., bool]


class CommandRefused(Exception):
    """The command is not allowed (for example, unlocking the door by voice)."""


class SilenceRefused(CommandRefused):
    """It is not safe to silence the alarm (see alarm.py)."""

    def __init__(self, problems: list[dict[str, str]]):
        super().__init__(" ".join(problem["message"] for problem in problems))
        self.problems = problems


class ToggleRefused(CommandRefused):
    """Toggle needs the device's current state, and it is not confirmed. On and off do not need it."""

    def __init__(self, device: str, reason: str):
        super().__init__(f"The {DEVICES[device]} was not toggled, because its current state is not confirmed: {reason}. Send on or off instead.")
        self.device, self.reason = device, reason


# Why a device's state is not confirmed, from its status in house_tools.py.
NOT_CONFIRMED = {
    "unknown": "it has not reported its state",
    "unknown_time": "its last report was stored by the broker, so it may be old",
    "stale": "the server has reconnected to the MQTT broker since its last report",
    "invalid": "its last report was not valid",
}


class CommandFailed(Exception):
    """The command was allowed but could not be sent (broker is down)."""


class Hub:
    """The middle of the server: takes in messages, keeps the state, raises alerts, runs commands."""

    def __init__(self, settings: Settings, db: Database, publish: Publish, clock: Callable[[], float] = time.time):
        self.s = settings
        self.db = db
        self.publish = publish
        self.now = clock
        self.steady = time.monotonic  # only for lengths of time: nobody can change this clock
        self.state = HomeState()
        self.state.steady = lambda: self.steady()
        self.rules = RuleEngine(settings, self.state)
        # Only what the tools need to read. They are not given the Hub or the database, which could change something.
        self.tools = HouseTools(self.state, settings, db.open_alert_summary, lambda: self.now())
        # JARVIS's saved history (Stage 2.3.6): only a way to open a read-only connection, never the Hub or a write.
        self.history = HistoryReader(db.reader, settings.zone(), settings.reading_store_interval)
        self.clients: set[Any] = set()  # websockets: anything with an async send_json
        self._state_sent_at = time.monotonic()  # a clock that never jumps
        self._mqtt_sent = self.state.mqtt
        self._last_stored: dict[str, tuple[float, float]] = {}  # when each metric was last saved, on both clocks
        self._saved_danger: dict[str, bool] = {}  # what is saved for each fire sensor
        self._saved_since_failure: set[str] = set()
        self._alarm_sounded: float | None = None  # when this server last sounded the alarm (steady clock)
        self.state.armed = db.get_setting("armed", "0") == "1"
        self._restore_dangers()

    # ---- live clients ------------------------------------------------------

    async def broadcast(self, message: dict) -> None:
        dead = []
        for client in list(self.clients):
            try:
                await client.send_json(message)
            except Exception:
                dead.append(client)
        for client in dead:
            self.clients.discard(client)

    def snapshot(self) -> dict:
        return self.state.snapshot(self.now(), self.s.present_timeout)

    def state_message(self) -> dict:
        """What the app shows. "live" says how old things are and what is connected, from the same tools as JARVIS.

        Alerts are not in it. This is sent every second or two, and counting them can be slow if there are very many.
        """
        tools = self.tools
        live = {
            "environment": tools.get_environment_status(),
            "plants": tools.get_plant_status(),
            "fire_and_gas": tools.get_fire_and_gas_status(),
            "devices": tools.get_device_status()["devices"],
            "door": tools.get_door_status(),
            "connectivity": tools.get_connectivity_status(),
            "heartbeat_seconds": HEARTBEAT_SECONDS,
        }
        return {"type": "state", "data": self.snapshot(), "live": live}

    async def broadcast_state(self) -> None:
        self._state_sent_at, self._mqtt_sent = time.monotonic(), self.state.mqtt
        await self.broadcast(self.state_message())

    # ---- connection to the broker ------------------------------------------

    def mqtt_up(self) -> None:
        self.state.mqtt = MqttLink(True, self.now(), self.state.mqtt.connection + 1)
        self.publish_armed()

    def mqtt_down(self) -> None:
        if self.state.mqtt.connected:
            self.state.mqtt = MqttLink(False, self.now(), self.state.mqtt.connection)

    def mqtt_refused(self, reason: str) -> None:
        """The broker refused the server's login. Nothing can arrive, so nothing new is confirmed."""
        link = self.state.mqtt
        if link.refused != reason:
            self.state.mqtt = MqttLink(False, self.now() if link.connected or link.since is None else link.since, link.connection, reason)

    async def command_refused(self, topic: str) -> None:
        """The broker refused a command that the server handed to it, so it never reached a board."""
        parts = topic.split("/")
        key = "door" if topic == "home/door/command" else f"actuator/{parts[2]}" if len(parts) == 4 and parts[3] == "command" else None
        if key is None:
            return
        self.state.refused[key] = self.state.pending.pop(key, None) or Pending("unknown", self.now(), self.steady())
        await self.broadcast_state()

    # ---- incoming messages -------------------------------------------------

    async def handle_message(self, topic: str, raw: bytes, retained: bool = False) -> None:
        """retained: the broker had stored this message and sent it again, so it can be old (see state.py)."""
        if len(raw) > MAX_PAYLOAD_BYTES:
            log.warning("Ignored oversized message on %s", topic)
            return
        try:
            data = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            log.warning("Ignored message that is not JSON on %s", topic)
            return
        if not isinstance(data, dict):
            return

        now = self.now()
        alerts: list[Alert] = []
        parts = topic.split("/")
        accepted = False

        if parts[:1] != ["home"]:
            return
        match parts[1:]:
            case ["env", "bathroom"]:
                self._check_mold()  # first, because a new reading would hide a gap before it
                accepted = self.state.apply_env(data, now, retained)
                # Not state.env: that also holds the last values of sensors that were left out or not valid.
                # There is nothing in env_fresh if the message was retained.
                for metric, value in self.state.env_fresh.items():
                    if metric in SAVED_CLIMATE:
                        self._store(metric, value, now)
                alerts = self.rules.on_env(self._damp_and_warm(), self.steady())
            case ["plant", "soil"]:
                accepted = self.state.apply_soil(data, now, retained)
                if accepted:
                    # Not state.soil: that also holds old values of plants that have stopped reporting.
                    # There is nothing in soil_fresh if the message was retained.
                    for pid, moisture in self.state.soil_fresh.items():
                        self._store(f"soil_{pid}", moisture, now)
                    alerts = self.rules.on_soil(now)
            case ["sensor", "fire"]:
                accepted = self.state.apply_fire(data, now, retained)
                if accepted and not retained:
                    self._save_dangers(now)  # straight away: not held back like the history
                if accepted:  # also if it was retained: a possible fire always counts
                    alerts = self.rules.on_fire_sensor(now)
            case ["door", "state"]:
                accepted = self.state.apply_door_state(data, now, retained)
            case ["door", "access"]:
                accepted = self._handle_access(data, now)
                if accepted:
                    alerts = self.rules.on_access(data, now)
            case ["actuator", name, "state"] if name in ACTUATORS:
                accepted = self.state.apply_actuator(name, data, now, retained)
            case ["camera", "event"]:
                accepted = data.get("type") in CAMERA_TYPES
                if accepted:
                    alerts = self.rules.on_camera(data, now)
                    self.state.last_camera = {
                        "type": data.get("type"),
                        "confidence": data.get("confidence"),
                        "name": data.get("name") if isinstance(data.get("name"), str) else None,
                        "snapshot": data.get("snapshot") if isinstance(data.get("snapshot"), str) else None,
                        "ts": now,
                    }
            case ["node", name, "status"]:
                accepted = self.state.apply_node(name, data, now, retained)
                if accepted:
                    self._check_mold()  # the board could be online again before the next tick
                    alerts = self.rules.on_node(name, self.state.nodes[name], now)
            case _:
                return

        if not accepted:
            log.warning("Ignored invalid message on %s", topic)
            return
        await self._publish_alerts(alerts)
        if not retained:  # a message the broker had stored can be old: it never sounds anything
            self._sound_alarm(alerts)
        await self.broadcast_state()

    def _handle_access(self, data: dict, now: float) -> bool:
        method, success = data.get("method"), data.get("success")
        user = data.get("user")
        if method not in ACCESS_METHODS or not isinstance(success, bool):
            return False
        if user is not None and (not isinstance(user, str) or len(user) > 40):
            return False
        self.db.add_access(now, method, user or None, success)
        return True

    def _store(self, metric: str, value: float, now: float) -> None:
        """Save a reading, but only every few seconds so the database does not fill up.

        The time that has passed is the larger of the two clocks', so moving the computer's clock back cannot stop
        saving. The saved time is still the normal clock's.
        """
        steady, last = self.steady(), self._last_stored.get(metric)
        if last is None or max(now - last[0], steady - last[1]) >= self.s.reading_store_interval:
            self._last_stored[metric] = (now, steady)
            self.db.add_reading(metric, value, now)

    # ---- fire and gas danger that survives a restart ---------------------------------------------------------
    # Saved in the settings table as danger.flame and danger.gas, only when a danger starts or ends. Nothing that
    # cannot be saved or loaded is ever taken to mean that there is no danger: silencing is refused instead.

    def _is_danger(self, key: str, value) -> bool:
        return value is True if key == "flame" else value >= self.s.gas_alert_level

    def _restore_dangers(self) -> None:
        try:
            for key, name in DANGER_SENSORS.items():
                raw = self.db.get_setting(f"danger.{name}")
                saved = json.loads(raw) if raw is not None else {"danger": False}
                if not isinstance(saved, dict) or not isinstance(saved.get("danger"), bool):
                    raise ValueError(f"danger.{name} is not in the right form")
                if saved["danger"]:
                    value, at = saved.get("value"), saved.get("at")
                    valid = value is True if key == "flame" else _num(value, 0, 100) is not None
                    if not valid or _num(at, 0, float("inf")) is None:
                        raise ValueError(f"danger.{name} is not in the right form")
                    self.state.restore(key, value, float(at))
                self._saved_danger[key] = saved["danger"]
        except Exception:
            log.exception("Could not load the saved fire and gas danger. Silencing the alarm is refused until it is saved again.")
            self.state.danger_storage_failed = True
            self._saved_danger.clear()

    def _save_dangers(self, now: float) -> None:
        """After a live fire message: saves each sensor whose danger started or ended. While saving has failed, it
        saves every new reading, and it only trusts the saved state again once both sensors have been saved."""
        st = self.state
        changed = {key: self._is_danger(key, value) for key, value in st.fire_fresh.items()}
        if not st.danger_storage_failed:
            changed = {key: danger for key, danger in changed.items() if self._saved_danger.get(key) != danger}
        if not changed:
            return
        try:
            # One transaction, so a crash cannot save one sensor of a message and lose the other.
            self.db.set_settings({
                f"danger.{DANGER_SENSORS[key]}": json.dumps({"danger": danger, "value": st.fire_fresh[key], "at": now})
                for key, danger in changed.items()
            })
        except Exception:
            log.exception("Could not save the fire and gas danger. Silencing the alarm is refused until it can be saved.")
            st.danger_storage_failed = True
            for key in changed:
                self._saved_danger.pop(key, None)
            self._saved_since_failure.clear()
            return
        self._saved_danger.update(changed)
        self._saved_since_failure.update(changed)
        if st.danger_storage_failed and self._saved_since_failure >= set(DANGER_SENSORS):
            st.danger_storage_failed = False

    def _damp_and_warm(self) -> bool | None:
        return self.tools.get_environment_status()["mold"]["damp_and_warm"]

    def _check_mold(self) -> None:
        self.rules.check_mold(self._damp_and_warm(), self.steady())

    # ---- alerts ------------------------------------------------------------

    async def _publish_alerts(self, alerts: list[Alert]) -> None:
        for a in alerts:
            ts = self.now()
            alert_id = self.db.add_alert(ts, a.type, a.severity, a.message, a.data)
            payload = {"id": alert_id, "type": a.type, "severity": a.severity, "message": a.message, "ts": ts}
            self.publish("home/alert", payload)
            if a.speak:
                self.publish("home/jarvis/say", {"text": a.message})
            await self.broadcast({"type": "alert", "data": {**payload, "data": a.data, "acknowledged": False}})

    def _sound_alarm(self, alerts: list[Alert]) -> None:
        """Sounds the buzzer for alerts just raised by a live message, if alarm.py says so (S06)."""
        if not alerts:
            return
        recent = self._alarm_sounded is not None and self.steady() - self._alarm_sounded < ALARM_SECONDS
        command = alarm_to_sound(alerts, self.tools, recent)
        if command is None:
            return
        if not self.publish("home/actuator/buzzer/command", command):
            log.error("Could not sound the alarm: the broker is not reachable")
            return
        if command["seconds"] == ALARM_SECONDS:
            self._alarm_sounded = self.steady()
        self.state.pending["actuator/buzzer"] = Pending("on", self.now(), self.steady())
        self.state.refused.pop("actuator/buzzer", None)

    async def tick(self) -> None:
        self._check_mold()
        # Without a message from the house, the app would not hear that the broker was lost.
        if self.state.mqtt != self._mqtt_sent or time.monotonic() - self._state_sent_at >= HEARTBEAT_SECONDS:
            await self.broadcast_state()

    async def run_ticker(self) -> None:
        while True:
            await asyncio.sleep(1)
            try:
                await self.tick()
            except Exception:
                log.exception("tick failed")

    # ---- commands (from the app or Jarvis) --------------------------------

    def set_actuator(self, name: str, cmd: ActuatorCommand) -> dict:
        if name not in ACTUATORS:
            raise CommandRefused("Unknown device")
        action = cmd.action
        if action == "toggle":
            action = self._opposite(name)
        # "On for 1 second" also stops the buzzer, because the board then turns it off by itself. There is nothing to
        # wait for between this check and sending, so a new reading cannot arrive in the middle.
        if name == "buzzer" and (action == "off" or cmd.seconds is not None):
            problems = silence_problems(self.tools)
            if problems:
                raise SilenceRefused(problems)
        payload: dict = {"action": action}
        seconds = cmd.seconds
        if name == "pump" and action == "on":
            # The pump must never be left running, so it always gets a time limit.
            seconds = min(seconds or PUMP_DEFAULT_SECONDS, PUMP_MAX_SECONDS)
        if seconds is not None and action == "on":
            payload["seconds"] = seconds
        if not self.publish(f"home/actuator/{name}/command", payload):
            raise CommandFailed("Could not reach the house. Is the broker running?")
        self.state.pending[f"actuator/{name}"] = Pending(action, self.now(), self.steady())
        self.state.refused.pop(f"actuator/{name}", None)
        return payload

    def _opposite(self, name: str) -> str:
        """What toggle means now. It never guesses: the last report must be live, on this connection, from a board that
        is not offline, and no command can be waiting for an answer. Nothing can arrive while this runs."""
        device = self.tools.get_device_status()["devices"][name]
        if device["pending_command"]:
            reason = "a command sent to it has not been confirmed yet"
        elif device["status"] == "disconnected":
            reason = "the server is not connected to the MQTT broker" if device["problem"] == "mqtt_disconnected" else f"the {device['board']} board is offline"
        elif device["status"] != "reported" or device["state"] not in ("on", "off"):
            reason = NOT_CONFIRMED.get(device["status"], "it cannot be confirmed now")
        else:
            return "off" if device["state"] == "on" else "on"
        raise ToggleRefused(name, reason)

    def set_door(self, cmd: DoorCommand) -> dict:
        if cmd.action == "unlock" and cmd.source == "voice":
            raise CommandRefused(f"The door cannot be unlocked by voice. {DOOR_WAYS_IN}")
        if cmd.action == "unlock" and cmd.source == "face":
            # Removed in Stage 3.1: a printed photo or a screen can fool a camera. No program may open the door by face.
            raise CommandRefused(f"The door cannot be unlocked by face recognition. {DOOR_WAYS_IN}")
        payload: dict = {"action": cmd.action}
        if cmd.action == "unlock":
            # The board locks the door again by itself, so it is never left open.
            payload["seconds"] = cmd.seconds or DOOR_UNLOCK_DEFAULT_SECONDS
        if not self.publish("home/door/command", payload):
            raise CommandFailed("Could not reach the house. Is the broker running?")
        self.state.pending["door"] = Pending(cmd.action, self.now(), self.steady())
        self.state.refused.pop("door", None)
        # Nothing is saved here. The door board reports the unlock ("app" on home/door/access) once it has carried it
        # out, and that report is what goes in the access log: once, and never for a command that did not reach it.
        return payload

    async def set_armed(self, armed: bool) -> bool:
        """Always changes it on the server. Returns False if the boards could not be told."""
        self.state.armed = armed
        self.db.set_setting("armed", "1" if armed else "0")
        sent = self.publish_armed()
        await self.broadcast_state()
        return sent

    def publish_armed(self) -> bool:
        return self.publish("home/security/armed", {"armed": self.state.armed}, retain=True)

    def add_lab_result(self, result: LabResult) -> int:
        return self.db.add_lab_result(self.now(), result.result, result.target, result.notes, result.author)

    # ---- history -----------------------------------------------------------

    def readings(self, metric: str, limit: int, since_seconds: float) -> list[dict] | None:
        if not valid_metric(metric):
            return None
        since = self.now() - since_seconds if since_seconds > 0 else 0.0
        return self.db.readings(metric, limit, since)
