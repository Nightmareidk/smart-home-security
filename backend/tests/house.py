"""A pretend house for tests: a real Hub and an in-memory database, with no broker."""
import copy
import json

from app import jarvis
from app.config import Settings
from app.db import Database
from app.hub import Hub


class House:
    """Messages to the boards go into a list instead of to a broker. Time only moves when a test moves it."""

    def __init__(self, loop, armed=False, reachable=True, connected=True, db=None, **settings):
        self.loop, self.reachable = loop, reachable
        self.published, self.calls, self.broadcasts = [], [], []
        self.now = 1_000_000.0
        self.db = db or Database(":memory:")  # give the same one to pretend that the server restarted
        self.db.set_setting("armed", "1" if armed else "0")
        self.hub = Hub(Settings(_env_file=None, **{"mold_hold_seconds": 120, **settings}), self.db, self._publish, clock=lambda: self.now)
        self.clock_changed = 0.0
        self.hub.steady = lambda: self.now - self.clock_changed
        if connected:
            self.hub.mqtt_up()
            self.published.clear()  # connecting tells the boards if security is armed
        self.hub.clients.add(self)
        for name in ("set_actuator", "set_door", "set_armed"):
            self._record_calls(name)

    def _publish(self, topic, payload, retain=False):
        self.published.append((topic, payload))
        return self.reachable

    def _record_calls(self, name):
        real = getattr(self.hub, name)

        def recorded(*args):
            self.calls.append((name, *args))
            return real(*args)

        setattr(self.hub, name, recorded)

    async def send_json(self, message):
        self.broadcasts.append(message)

    def message(self, topic, data, **how):
        """A message from a board. With retained=True it is an old one that the broker had stored."""
        self.loop.run_until_complete(self.hub.handle_message(topic, json.dumps(data).encode(), **how))

    def tick(self):
        """What the server does every second."""
        self.loop.run_until_complete(self.hub.tick())

    def change_clock(self, seconds):
        """Someone changes the computer's clock. No time really passes, so the steady clock does not move."""
        self.now += seconds
        self.clock_changed += seconds

    def with_readings(self):
        self.message("home/env/bathroom", {"temp_c": 24.3, "humidity": 58})
        self.message("home/plant/soil", {"plants": [{"id": 1, "moisture_pct": 12}, {"id": 2, "moisture_pct": 48}]})
        self.message("home/door/state", {"locked": True})
        for name in ("light", "fan", "heater", "buzzer"):
            self.message(f"home/actuator/{name}/state", {"on": False})
        return self

    def with_everything(self):
        """Like with_readings, and every board is online and every safety sensor shows no danger."""
        for board in ("plant", "door", "cam"):
            self.message(f"home/node/{board}/status", {"online": True})
        self.message("home/sensor/fire", {"flame": False, "gas_level": 8})
        return self.with_readings()

    def say(self, text):
        return self.loop.run_until_complete(jarvis.run(self.hub, text))

    def everything(self):
        """All that could change: messages, Hub calls, live updates, all the state in memory, and every saved row."""
        memory = {name: value for name, value in vars(self.hub.state).items()}
        saved = list(self.db._conn.iterdump())
        return copy.deepcopy((self.published, self.calls, self.broadcasts, memory, vars(self.hub).get("mqtt"), saved))

    def sent(self, topic):
        return [payload for t, payload in self.published if t == topic]
