from dataclasses import dataclass, field

from .config import Settings
from .state import HomeState


@dataclass
class Alert:
    type: str
    severity: str  # info, warning, critical
    message: str
    data: dict = field(default_factory=dict)
    speak: bool = False  # should Jarvis say it out loud


DRY_RECOVERY = 5.0  # points above the dry limit that end a plant's dry spell (a new spell gets a new warning)


class RuleEngine:
    """Decides when something is worth an alert. Pure logic: no network, no database.

    The caller updates the state first, then asks the engine what to do about it.
    Time is passed in, so tests can control it.

    Mold: only time between real readings counts, and only while both can be trusted (HouseTools decides that). Only a
    new reading can raise or end a warning. Everything else can only stop the timer.
    """

    def __init__(self, settings: Settings, state: HomeState):
        self.s = settings
        self.state = state
        self._last_alert: dict[str, float] = {}
        self._failed_attempts: list[float] = []
        self._measured: dict[str, float] = {}  # when each climate reading arrived (Hub.steady)
        self._dry: set = set()  # plants whose dry spell already has its warning

    def _cooldown_ok(self, key: str, now: float, cooldown: float | None = None) -> bool:
        wait = self.s.alert_cooldown if cooldown is None else cooldown
        last = self._last_alert.get(key)
        if last is not None and now - last < wait:
            return False
        self._last_alert[key] = now
        return True

    # ---- sensors -----------------------------------------------------------

    def _older_reading(self) -> float | None:
        """When the older of the newest temperature and humidity arrived, or None if one never did."""
        times = [self._measured.get(key) for key in ("temp_c", "humidity")]
        return None if None in times else min(times)

    def check_mold(self, damp_and_warm: bool | None, steady: float) -> bool | None:
        """Starts the time again if there was a gap. It never raises or ends a warning.

        Call it every second, and before each climate message, because a new reading would hide a gap before it.

        damp_and_warm comes from HouseTools, and is None if the air cannot be checked. This returns the same, but also
        None if a reading is too old on the steady clock, which nobody can change. If the computer's clock is moved
        back, old readings can look new again.
        """
        older = self._older_reading()
        if older is None or steady - older > self.s.fresh_seconds("environment"):
            damp_and_warm = None
        if not damp_and_warm:
            self.state.mold_since, self.state.mold_seconds = None, 0.0
        return damp_and_warm

    def on_env(self, damp_and_warm: bool | None, steady: float) -> list[Alert]:
        """Call it after every climate message, even if nothing in it was valid: that must stop the timer."""
        st = self.state
        for key in st.env_fresh:
            self._measured[key] = steady
        damp_and_warm = self.check_mold(damp_and_warm, steady)
        older = self._older_reading()
        if damp_and_warm is None or older is None:
            return []
        if not damp_and_warm:
            was_risk, st.mold_risk = st.mold_risk, False
            return [Alert("mold_risk", "info", "Humidity and temperature are back to safe levels.")] if was_risk else []

        if st.mold_since is None:
            st.mold_since = steady
        # Up to the older of the two newest readings. After that, only one of them has been measured again.
        st.mold_seconds = max(0.0, older - st.mold_since)
        if st.mold_risk or st.mold_seconds < self.s.mold_hold_seconds:
            return []
        st.mold_risk = True
        env = st.env
        minutes = max(1, round(st.mold_seconds / 60))
        return [
            Alert(
                "mold_risk",
                "warning",
                f"Mold risk: humidity {env['humidity']:.0f}% and {env['temp_c']:.0f} °C "
                f"for about {minutes} min. Switch on the fan or open a window.",
                {"humidity": env["humidity"], "temp_c": env["temp_c"]},
                speak=True,
            )
        ]

    def on_soil(self, now: float) -> list[Alert]:
        """One warning per dry spell of a plant. Before the fix, a plant that stayed dry got a new warning every 5 minutes
        (the simulator: about 24 an hour for two plants). A new spell starts only after the plant has recovered to
        DRY_RECOVERY points above the dry limit, so readings that hover around the limit do not raise it again and again."""
        alerts = []
        # Only new readings. state.soil also has the old values of plants that have stopped reporting.
        for pid, moisture in self.state.soil_fresh.items():
            if moisture >= self.s.soil_dry_pct + DRY_RECOVERY:
                self._dry.discard(pid)  # watered: the next dry spell is a new one
            elif moisture < self.s.soil_dry_pct and pid not in self._dry and self._cooldown_ok(f"plant_dry:{pid}", now, 300):
                self._dry.add(pid)
                alerts.append(
                    Alert("plant_dry", "warning", f"Plant {pid} is dry ({moisture:.0f}%).", {"plant": pid, "moisture_pct": moisture})
                )
        return alerts

    def on_fire_sensor(self, now: float) -> list[Alert]:
        fire = self.state.fire_fresh  # only new readings, like in on_soil
        if (fire.get("flame") or fire.get("gas_level", 0) >= self.s.gas_alert_level) and self._cooldown_ok("fire", now, 30):
            why = "flame sensor" if fire.get("flame") else "gas sensor"
            return [Alert("fire", "critical", f"Possible fire: {why} triggered.", {**fire, "ts": now}, speak=True)]
        return []

    # ---- camera and door ---------------------------------------------------

    def on_camera(self, event: dict, now: float) -> list[Alert]:
        kind = event.get("type")
        confidence = event.get("confidence")
        confident = isinstance(confidence, (int, float)) and confidence >= self.s.camera_min_confidence
        name = event.get("name") if isinstance(event.get("name"), str) and event.get("name") else None
        snapshot = event.get("snapshot") if isinstance(event.get("snapshot"), str) else None
        data = {"type": kind, "confidence": confidence, "name": name, "snapshot": snapshot}

        if name:
            self.state.mark_present(name, now)
        if kind in ("fire", "smoke"):
            if confident and self._cooldown_ok("fire", now, 30):
                return [Alert("fire", "critical", f"Camera sees {kind}.", data, speak=True)]
            return []
        if kind in ("person", "face") and not name and confident:
            # A shape with no name right after a known person is almost certainly the same person.
            # An unknown FACE is stronger evidence, so it always counts.
            # Stage 3.1: an event with a "visit" comes from the one camera program, which has already told the people
            # in the picture apart. Its unnamed person is somebody else, so a known person never hides them.
            if kind == "person" and not isinstance(event.get("visit"), str) and self._known_recently(now):
                return []
            if self.state.armed and self._cooldown_ok("intrusion", now, 20):
                return [Alert("intrusion", "critical", "Possible intruder: unknown person while the system is armed.", data, speak=True)]
            if self._cooldown_ok("unknown_person", now, 60):
                return [Alert("unknown_person", "info", "An unknown person was seen by the camera.", data)]
        return []

    def _known_recently(self, now: float) -> bool:
        return any(now - seen <= self.s.known_grace_seconds for seen in self.state.people.values())

    def on_access(self, event: dict, now: float) -> list[Alert]:
        success = event.get("success")
        user = event.get("user") if isinstance(event.get("user"), str) and event.get("user") else None
        method = event.get("method", "unknown")
        if success is True:
            if user:
                self.state.mark_present(user, now)
            self._failed_attempts.clear()
            return []
        if success is False:
            self._failed_attempts = [t for t in self._failed_attempts if now - t <= self.s.failed_unlock_window]
            self._failed_attempts.append(now)
            if len(self._failed_attempts) >= self.s.failed_unlock_limit and self._cooldown_ok("door_failed", now, 60):
                return [
                    Alert(
                        "door_failed_attempts",
                        "critical" if self.state.armed else "warning",
                        f"{len(self._failed_attempts)} failed door attempts in a minute (last: {method}).",
                        {"method": method},
                        speak=True,
                    )
                ]
        return []

    def on_node(self, name: str, online: bool, now: float) -> list[Alert]:
        if not online and self._cooldown_ok(f"node_offline:{name}", now, 30):
            return [Alert("node_offline", "warning", f"The {name} board went offline.", {"node": name})]
        return []
