"""Hardware-level simulation of the door board, built from the parts in the team's Proteus file (door_sys_simul.pdsprj):
LilyGO T-Display S3, R307/AS608 fingerprint sensor (UART), 3 x 4 phone keypad, relay driven by a 2N2222 with a flyback
diode, and a buzzer.

Like plant_sim.py, the board's REAL logic (firmware/door-node/door_core.cpp, compiled for this laptop) runs here. The parts
are modelled the way they behave: a keypad with contact bounce and human typing speed, a fingerprint sensor that takes
about a second to search and sometimes rejects an enrolled finger, a relay and lock that take a few milliseconds to move,
and a buzzer. Messages go to the broker with the real door-board login and TLS.

Run: python hardware/door_sim.py --login <folder with logins.json> [--control-port 8772] [--pin 123456]
Control (this laptop only): GET /state, POST /inject/<what>:  type?value=123456#   finger?value=1   stranger   key?value=5
"""
import argparse
import ctypes
import json
import os
import random
import ssl
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "firmware" / "door-node" / "door_core.cpp"
BUILD = Path(__file__).resolve().parent / "build"
DEFAULT_PIN = "482916"
USERS = {1: "sara", 2: "ali"}  # enrolled fingers (the R307 keeps them in its own flash)


class DoorInputs(ctypes.Structure):
    _fields_ = [("key", ctypes.c_char), ("finger_event", ctypes.c_uint8), ("finger_id", ctypes.c_uint16)]


class DoorOutputs(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint8) for n in ("relay_on", "buzzer_on", "locked", "armed", "locked_out", "pin_len")]


def build_core() -> ctypes.CDLL:
    BUILD.mkdir(exist_ok=True)
    out = BUILD / ("door_core.dll" if os.name == "nt" else "door_core.so")
    if not out.exists() or out.stat().st_mtime < max(SRC.stat().st_mtime, SRC.with_suffix(".h").stat().st_mtime):
        done = subprocess.run(["g++", "-std=c++11", "-O2", "-Wall", "-Wextra", "-shared", "-fPIC", "-static-libgcc", "-static-libstdc++",
                               "-o", str(out), str(SRC)], capture_output=True, text=True)
        if done.returncode:
            sys.exit(f"The firmware logic did not compile:\n{done.stderr[:2000]}")
    lib = ctypes.CDLL(str(out))
    lib.door_init.argtypes = [ctypes.c_uint32, ctypes.c_char_p]
    lib.door_set_user.argtypes = [ctypes.c_uint16, ctypes.c_char_p]
    lib.door_tick.argtypes = [ctypes.c_uint32, ctypes.POINTER(DoorInputs)]
    lib.door_command.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
    lib.door_pop.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
    lib.door_pop.restype = ctypes.c_int
    lib.door_outputs.argtypes = [ctypes.c_uint32, ctypes.POINTER(DoorOutputs)]
    return lib


class Parts:
    """The keypad, the R307 and the lock as the board sees them."""

    def __init__(self, rng: random.Random):
        self.rng = rng
        self.key_queue: list[tuple[float, str]] = []     # (time the finger hits the key, key)
        self.finger_queue: list[tuple[float, int | None]] = []  # (time the finger touches the glass, enrolled id or None)
        self.pressed: str | None = None
        self.pressed_until = 0.0
        self.sensor_busy_until = 0.0
        self.faults: set[str] = set()
        self.lock_open = False
        self.lock_open_at = 0.0
        self.beep_log: list[tuple[float, float]] = []    # (start, end) of every buzzer sound
        self._buzz_start: float | None = None

    # keypad: a press lasts 80 to 160 ms and the contact bounces for the first few ms; the firmware needs a clean key
    def keypad_scan(self, t: float) -> str:
        if "keypad_dead" in self.faults:
            return "\0"
        if self.pressed and t < self.pressed_until:
            return "\0"  # already reported this press (the library reports a key once)
        if self.key_queue and self.key_queue[0][0] <= t:
            _, k = self.key_queue.pop(0)
            self.pressed, self.pressed_until = k, t + self.rng.uniform(0.08, 0.16)
            return k
        return "\0"

    # R307: it needs about 0.8 s to image, extract and search. An enrolled finger is rejected about 3 times in 100.
    def finger_poll(self, t: float) -> tuple[int, int]:
        if "finger_dead" in self.faults or t < self.sensor_busy_until or not self.finger_queue or self.finger_queue[0][0] > t:
            return 0, 0
        _, who = self.finger_queue.pop(0)
        self.sensor_busy_until = t + self.rng.uniform(0.6, 1.1)
        if who is not None and self.rng.random() > 0.03:
            return 1, who
        return 2, 0

    def drive_lock(self, relay_on: int, t: float):
        """Relay + solenoid: they need about 15 to 40 ms to move."""
        if relay_on and not self.lock_open and self.lock_open_at == 0.0:
            self.lock_open_at = t + self.rng.uniform(0.015, 0.04)
        if not relay_on:
            self.lock_open, self.lock_open_at = False, 0.0
        if self.lock_open_at and t >= self.lock_open_at:
            self.lock_open = True
            self.lock_open_at = 0.0

    def drive_buzzer(self, on: int, t: float):
        if on and self._buzz_start is None:
            self._buzz_start = t
        if not on and self._buzz_start is not None:
            self.beep_log.append((self._buzz_start, t))
            self._buzz_start = None


class DoorBoard:
    """login_dir=None runs without a broker and with a virtual clock (for tests): call advance(seconds)."""

    TICK = 0.02

    def __init__(self, login_dir: Path | None, pin: str = DEFAULT_PIN, seed: int | None = None):
        self.lib = build_core()
        self.rng = random.Random(seed)
        self.parts = Parts(self.rng)
        self.pin = pin
        self.out = DoorOutputs()
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.sent: list[tuple[str, str, int]] = []
        self.virtual = login_dir is None
        self.vt = 0.0
        self.t0 = time.monotonic()
        self.lib.door_init(self.now_ms(), pin.encode())
        for uid, name in USERS.items():
            self.lib.door_set_user(uid, name.encode())
        self.connected = self.virtual
        self.client = None if self.virtual else self._client(login_dir)
        if self.virtual:
            self.lib.door_on_connect()
            self.flush()

    def clock(self) -> float:
        return self.vt if self.virtual else time.monotonic() - self.t0

    def now_ms(self) -> int:
        return int(self.clock() * 1000) & 0xFFFFFFFF

    def _client(self, login_dir: Path):
        import paho.mqtt.client as mqtt

        settings = json.loads((login_dir / "simulator.json").read_text(encoding="utf-8"))
        logins = json.loads((login_dir / "logins.json").read_text(encoding="utf-8"))
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="door-board")
        c.username_pw_set("door-board", logins["door-board"])  # the real door board's login, never printed
        c.tls_set(ca_certs=settings["ca_file"], cert_reqs=ssl.CERT_REQUIRED)
        c.will_set("home/node/door/status", '{"online": false}', qos=1, retain=True)
        c.on_connect = self._on_connect
        c.on_disconnect = lambda *a, **k: setattr(self, "connected", False)
        c.on_message = lambda cl, u, m: self.command(m.topic, m.payload[:400].decode("utf-8", "replace"))
        c.reconnect_delay_set(1, 30)
        c.connect_async(settings["host"], settings["port"], keepalive=30)
        c.loop_start()
        return c

    def _on_connect(self, client, userdata, flags, rc, props=None):
        if rc.is_failure:
            print(f"The broker refused the door board's login ({rc}).")
            return
        client.subscribe([("home/door/command", 1), ("home/actuator/buzzer/command", 1), ("home/security/armed", 1)])
        self.connected = True
        with self.lock:
            self.lib.door_on_connect()
        self.flush()

    def command(self, topic: str, payload: str):
        with self.lock:
            self.lib.door_command(topic.encode(), payload.encode()[:400] + b"\0", self.now_ms())
        self.flush()

    def flush(self):
        topic, payload, ret = ctypes.create_string_buffer(48), ctypes.create_string_buffer(120), ctypes.c_int()
        while True:
            with self.lock:
                got = self.lib.door_pop(topic, 48, payload, 120, ctypes.byref(ret))
            if not got:
                return
            self.sent.append((topic.value.decode(), payload.value.decode(), ret.value))
            self.sent = self.sent[-400:]
            if self.connected and self.client:
                self.client.publish(topic.value.decode(), payload.value.decode(), qos=1 if ret.value else 0, retain=bool(ret.value))

    def tick(self):
        t = self.clock()
        k = self.parts.keypad_scan(t)
        ev, fid = self.parts.finger_poll(t)
        inp = DoorInputs(k.encode(), ev, fid)
        with self.lock:
            self.lib.door_tick(self.now_ms(), ctypes.byref(inp))
            self.lib.door_outputs(self.now_ms(), ctypes.byref(self.out))
        self.parts.drive_lock(self.out.relay_on, t)
        self.parts.drive_buzzer(self.out.buzzer_on, t)
        self.flush()

    def advance(self, seconds: float):
        for _ in range(int(round(seconds / self.TICK))):
            self.vt += self.TICK
            self.tick()

    @staticmethod
    def _pause(seconds: float):
        try:
            time.sleep(max(0.0, seconds))
        except OSError:  # Windows sometimes refuses a sleep when the machine is very busy: skip it, never stop the board
            pass

    def run(self):
        while not self.stop.is_set():
            start = time.monotonic()
            self.tick()
            self._pause(self.TICK - (time.monotonic() - start))

    # ---- what a person at the door does -----------------------------------------------------------------------------

    def type_keys(self, keys: str, speed: float = 1.0):
        t = self.clock() + 0.1
        for ch in keys:
            self.parts.key_queue.append((t, ch))
            t += self.rng.uniform(0.25, 0.5) * speed
        return t

    def put_finger(self, user_id: int | None):
        self.parts.finger_queue.append((self.clock() + 0.1, user_id))

    def inject(self, what: str, value=None) -> str:
        if what == "type":
            self.type_keys(str(value))
        elif what == "finger":
            self.put_finger(int(value))
        elif what == "stranger":
            self.put_finger(None)
        elif what in ("keypad_dead", "finger_dead"):
            self.parts.faults.add(what)
        elif what == "repair":
            self.parts.faults.clear()
        else:
            return f"unknown: {what}"
        return "ok"

    def state(self) -> dict:
        o = self.out
        return {"relay_on": bool(o.relay_on), "lock_open": self.parts.lock_open, "buzzer": bool(o.buzzer_on), "armed": bool(o.armed),
                "locked_out": bool(o.locked_out), "digits_typed": o.pin_len, "connected": self.connected,
                "beeps": len(self.parts.beep_log)}

    def close(self):
        self.stop.set()
        if self.client:
            try:
                self.client.publish("home/node/door/status", '{"online": false}', qos=1, retain=True).wait_for_publish(2)
            except Exception:
                pass
            self.client.loop_stop()
            self.client.disconnect()


def control_server(board: DoorBoard, port: int) -> ThreadingHTTPServer:
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, obj):
            body = json.dumps(obj).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._send(board.sent[-40:] if self.path.startswith("/sent") else board.state())

        def do_POST(self):
            parts = self.path.split("?")[0].strip("/").split("/")
            value = self.path.split("value=")[1] if "value=" in self.path else None
            self._send({"result": board.inject(parts[1], value.replace("%23", "#") if value else value) if len(parts) == 2 and parts[0] == "inject" else "not found"})

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--login", required=True, type=Path)
    p.add_argument("--control-port", type=int, default=8772)
    p.add_argument("--pin", default=DEFAULT_PIN, help="the keypad PIN in this simulation (the real one is in secrets.h)")
    a = p.parse_args()
    board = DoorBoard(a.login, a.pin)
    control_server(board, a.control_port)
    print(f"Door board simulation running. Control: http://127.0.0.1:{a.control_port}/state (Ctrl+C to stop)")
    try:
        board.run()
    except KeyboardInterrupt:
        pass
    finally:
        board.close()


if __name__ == "__main__":
    main()
