"""Hardware-level simulation of the plant board (ESP32-C3 Super Mini) and everything wired to it.

This is NOT the message-level pretend board in simulator/sim.py. Here:

  - a physical model makes the electrical signals the real parts would give: ADC counts of the soil sensors, the MQ-2 and
    the MAX9814 microphone, the flame module's pin level, and the BME680's temperature, humidity, pressure and gas
    resistance (with noise, lag, warm-up, quantisation and faults);
  - the REAL firmware logic (firmware/plant-node/plant_core.cpp, compiled for this laptop) turns those signals into
    messages: calibration, filtering, claps, the pump limit, "no value if the sensor is dead";
  - the messages go to the real broker with the real board's login (plant-board) and TLS, so the broker's topic rules are
    tested too;
  - the relays the firmware switches feed back into the physics (humidifier, fan, pump, lights).

What it cannot tell you: how YOUR sensors read. The calibration numbers in plant_core.h are typical values. Measure the
real parts and change them there. See docs/SIMULATION.md.

Run:  python hardware/plant_sim.py --login <folder with logins.json>  [--speed 1] [--control-port 8770]
"""
import argparse
import ctypes
import json
import math
import os
import random
import ssl
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import paho.mqtt.client as mqtt

ROOT = Path(__file__).resolve().parents[2]
CORE_SRC = ROOT / "firmware" / "plant-node" / "plant_core.cpp"
BUILD = Path(__file__).resolve().parent / "build"


class PlantInputs(ctypes.Structure):
    _fields_ = [("soil1_adc", ctypes.c_uint16), ("soil2_adc", ctypes.c_uint16), ("gas_adc", ctypes.c_uint16),
                ("flame_pin_low", ctypes.c_uint8), ("bme_ok", ctypes.c_uint8),
                ("bme_temp_c", ctypes.c_float), ("bme_humidity", ctypes.c_float),
                ("bme_pressure_hpa", ctypes.c_float), ("bme_gas_ohm", ctypes.c_float)]


class PlantOutputs(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint8) for n in ("light", "growlight", "pump", "fan", "humidifier")]


def build_core() -> ctypes.CDLL:
    """Compiles the board's own source file for this laptop and loads it."""
    BUILD.mkdir(exist_ok=True)
    out = BUILD / ("plant_core.dll" if os.name == "nt" else "plant_core.so")
    if not out.exists() or out.stat().st_mtime < max(CORE_SRC.stat().st_mtime, CORE_SRC.with_suffix(".h").stat().st_mtime):
        cmd = ["g++", "-std=c++11", "-O2", "-Wall", "-Wextra", "-shared", "-fPIC", "-static-libgcc", "-static-libstdc++",
               "-o", str(out), str(CORE_SRC)]
        done = subprocess.run(cmd, capture_output=True, text=True)
        if done.returncode:
            sys.exit(f"The firmware logic did not compile:\n{done.stderr[:2000]}")
        if done.stderr.strip():
            print("compiler warnings:\n" + done.stderr[:1500])
    lib = ctypes.CDLL(str(out))
    lib.plant_init.argtypes = [ctypes.c_uint32]
    lib.plant_mic_sample.argtypes = [ctypes.c_uint32, ctypes.c_uint16]
    lib.plant_tick.argtypes = [ctypes.c_uint32, ctypes.POINTER(PlantInputs)]
    lib.plant_command.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
    lib.plant_pop.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
    lib.plant_pop.restype = ctypes.c_int
    lib.plant_outputs.argtypes = [ctypes.POINTER(PlantOutputs)]
    return lib


class Room:
    """The bathroom corner and two plants. Time in seconds; one call to step() moves it forward."""

    def __init__(self, rng: random.Random):
        self.rng = rng
        self.temp = 23.4
        self.humidity = 51.0
        self.voc = 0.0            # 0 clean ... 1 very bad air
        self.smoke = 0.0          # 0..1 what the MQ-2 sees
        self.flame = False
        self.soil = [55.0, 48.0]  # true moisture, percent
        self.pressure = 1011.3
        self.clap_queue: list[float] = []  # times (sim seconds) when a clap happens
        self.t = 0.0
        self.humid_boost = 0.0    # extra moisture source, for example a shower
        # the parts, with their own slightly different electrical behaviour
        self.soil_dry = (2920, 2870)
        self.soil_wet = (1270, 1230)
        self.mq_lag = 0.0
        self.bme_t, self.bme_h = self.temp, self.humidity  # the chip reacts slowly to the room
        self.faults: set[str] = set()

    def step(self, dt: float, out: PlantOutputs):
        rng = self.rng
        self.t += dt
        hum_target = 49.0
        if out.humidifier:
            hum_target = 94.0
        hum_target += self.humid_boost
        if out.fan:
            hum_target = 44.0 + (hum_target - 44.0) * 0.25
        rate = 0.05 if out.humidifier else 0.02
        if out.fan:
            rate = 0.08
        self.humidity += (hum_target - self.humidity) * min(1.0, rate * dt) + rng.gauss(0, 0.02)
        self.humidity = max(5.0, min(100.0, self.humidity))
        temp_target = 23.2 + (0.9 if out.growlight else 0) + (0.3 if out.light else 0) + (2.2 if self.flame else 0)
        if out.humidifier:
            temp_target -= 0.3  # evaporation cools a little
        self.temp += (temp_target - self.temp) * min(1.0, 0.015 * dt) + rng.gauss(0, 0.005)
        self.pressure += rng.gauss(0, 0.004)
        voc_target = 0.05 + (0.35 if self.humidity > 80 else 0) + (0.5 if self.flame else 0)
        self.voc += (voc_target - self.voc) * min(1.0, 0.03 * dt)
        smoke_target = 0.9 if self.flame else 0.0
        self.smoke += (smoke_target - self.smoke) * min(1.0, (0.25 if self.flame else 0.05) * dt)
        # soil: evaporation is faster when warm and under the grow light; the pump waters plant 1
        evap = 0.0025 * (1 + max(0.0, self.temp - 22) * 0.15) * (1.6 if out.growlight else 1.0)
        for i in range(2):
            gain = 0.9 if (out.pump and i == 0) else 0.0
            self.soil[i] = max(0.0, min(100.0, self.soil[i] + (gain - evap * (1 + self.soil[i] / 80)) * dt))
        # the BME680 follows the room with a delay of a few seconds
        k = min(1.0, dt / 8.0)
        self.bme_t += (self.temp - self.bme_t) * k
        self.bme_h += (self.humidity - self.bme_h) * k

    # ---- the signals on the pins -----------------------------------------------------------------------------------

    def soil_adc(self, i: int) -> int:
        if f"soil{i + 1}_unplugged" in self.faults:
            return 4095 if i else 0
        frac = self.soil[i] / 100.0
        frac = frac + 0.04 * math.sin(frac * math.pi) * 0.5  # the sensor is not perfectly linear
        adc = self.soil_dry[i] - frac * (self.soil_dry[i] - self.soil_wet[i])
        adc += (self.temp - 23.0) * 1.5 + self.rng.gauss(0, 11)
        return int(max(0, min(4095, adc)))

    def gas_adc(self, now: float) -> int:
        warm = max(0.0, 1.0 - now / 15.0)  # the MQ-2 heater: starts high, settles in 15 s
        adc = 420 + self.smoke * 2500 + warm * 1300 + self.rng.gauss(0, 14)
        return int(max(0, min(4095, adc)))

    def flame_pin_low(self) -> int:
        if self.flame:
            return 0 if self.rng.random() < 0.04 else 1  # IR flame modules flicker
        return 1 if self.rng.random() < 0.002 else 0      # and sometimes give a false alarm for one read

    def bme(self) -> tuple[int, float, float, float, float]:
        if "bme_dead" in self.faults:
            return 0, 0.0, 0.0, 0.0, 0.0
        t = round(self.bme_t + self.rng.gauss(0, 0.05), 2)
        h = round(self.bme_h + self.rng.gauss(0, 0.25), 2)
        p = round(self.pressure + self.rng.gauss(0, 0.08), 2)
        gas = 150000.0 * math.exp(-3.2 * self.voc) * (1 + self.rng.gauss(0, 0.02)) - 800 * max(0, h - 50)
        return 1, t, h, p, max(2000.0, gas)

    def mic_adc(self, t: float) -> int:
        v = 2048 + self.rng.gauss(0, 22)
        for c in self.clap_queue:
            age = t - c
            if 0 <= age < 0.06:
                v += 1500 * math.exp(-age / 0.012) * math.cos(age * 2 * math.pi * 600) * (0.9 + 0.2 * self.rng.random())
        return int(max(0, min(4095, v)))


class PlantBoard:
    """login_dir=None runs without a broker and with a virtual clock (for tests): call advance(seconds)."""

    def __init__(self, login_dir: Path | None, speed: float = 1.0, seed: int | None = None):
        self.lib = build_core()
        self.speed = speed
        self.rng = random.Random(seed)
        self.room = Room(self.rng)
        self.outputs = PlantOutputs()
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.sent: list[tuple[str, str, int]] = []  # (topic, payload, retained): what the board put on the wire
        self.virtual = login_dir is None
        self.vt = 0.0
        self.t0 = time.monotonic()
        self.lib.plant_init(self.now_ms())
        self.connected = self.virtual
        self.client = None if self.virtual else self._client(login_dir)
        if self.virtual:
            self.lib.plant_on_connect()
            self.flush()

    def clock(self) -> float:
        return self.vt if self.virtual else time.monotonic() - self.t0

    def now_ms(self) -> int:
        return int(self.clock() * 1000) & 0xFFFFFFFF

    def command(self, topic: str, payload: str):
        """What the broker would deliver to the board."""
        with self.lock:
            self.lib.plant_command(topic.encode(), payload.encode()[:400] + b"\0", self.now_ms())
        self.flush()

    def advance(self, seconds: float):
        """Virtual clock only: run the board for this many seconds (in 100 ms ticks)."""
        for _ in range(int(round(seconds * 10))):
            self.vt += 0.1
            self.tick(0.1 * self.speed)

    def _client(self, login_dir: Path) -> mqtt.Client:
        settings = json.loads((login_dir / "simulator.json").read_text(encoding="utf-8"))
        logins = json.loads((login_dir / "logins.json").read_text(encoding="utf-8"))
        # The password is the REAL plant board's own. It is never printed.
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="plant-board")
        c.username_pw_set("plant-board", logins["plant-board"])
        c.tls_set(ca_certs=settings["ca_file"], cert_reqs=ssl.CERT_REQUIRED)
        c.will_set("home/node/plant/status", '{"online": false}', qos=1, retain=True)
        c.on_connect = self._on_connect
        c.on_disconnect = lambda *a, **k: setattr(self, "connected", False)
        c.on_message = self._on_message
        c.reconnect_delay_set(1, 30)
        c.connect_async(settings["host"], settings["port"], keepalive=30)
        c.loop_start()
        return c

    def _on_connect(self, client, userdata, flags, rc, props=None):
        if rc.is_failure:
            print(f"The broker refused the plant board's login ({rc}).")
            return
        client.subscribe([(f"home/actuator/{n}/command", 1) for n in ("light", "growlight", "pump", "fan", "humidifier")])
        self.connected = True
        with self.lock:
            self.lib.plant_on_connect()
        self.flush()

    def _on_message(self, client, userdata, msg):
        self.command(msg.topic, msg.payload[:400].decode("utf-8", "replace"))

    def flush(self):
        topic, payload, ret = ctypes.create_string_buffer(64), ctypes.create_string_buffer(200), ctypes.c_int()
        while True:
            with self.lock:
                got = self.lib.plant_pop(topic, 64, payload, 200, ctypes.byref(ret))
            if not got:
                return
            self.sent.append((topic.value.decode(), payload.value.decode(), ret.value))
            self.sent = self.sent[-400:]
            if self.connected and self.client:  # a real board sends nothing while Wi-Fi or the broker is away
                self.client.publish(topic.value.decode(), payload.value.decode(), qos=1 if ret.value else 0, retain=bool(ret.value))

    def tick(self, dt: float):
        """One 100 ms step of the board: physics, 100 microphone samples, one pass of the firmware logic."""
        with self.lock:
            self.lib.plant_outputs(ctypes.byref(self.outputs))
            out = PlantOutputs(self.outputs.light, self.outputs.growlight, self.outputs.pump, self.outputs.fan, self.outputs.humidifier)
        room = self.room
        room.step(dt, out)
        now = self.clock()
        for s in range(100):  # a 1 kHz microphone
            t = now - 0.1 + s / 1000.0
            with self.lock:
                self.lib.plant_mic_sample(int(t * 1000) & 0xFFFFFFFF, room.mic_adc(t))
        room.clap_queue = [c for c in room.clap_queue if now - c < 0.3]
        ok, bt, bh, bp, bg = room.bme()
        inp = PlantInputs(room.soil_adc(0), room.soil_adc(1), room.gas_adc(now), room.flame_pin_low(), ok, bt, bh, bp, bg)
        with self.lock:
            self.lib.plant_tick(self.now_ms(), ctypes.byref(inp))
        self.flush()

    @staticmethod
    def _pause(seconds: float):
        try:
            time.sleep(max(0.0, seconds))
        except OSError:  # Windows sometimes refuses a sleep when the machine is very busy: skip it, never stop the board
            pass

    def run(self):
        last = time.monotonic()
        while not self.stop.is_set():
            start = time.monotonic()
            self.tick((start - last) * self.speed if last != start else 0.1)
            last = start
            self._pause(0.1 - (time.monotonic() - start))

    # ---- things a tester does to the pretend house ---------------------------------------------------------------

    def inject(self, what: str, value=None) -> str:
        r, now = self.room, self.clock()
        if what == "clap":
            r.clap_queue += [now + 0.05, now + 0.45]
        elif what == "single_clap":
            r.clap_queue += [now + 0.05]
        elif what == "shower":
            r.humid_boost = 35.0
            threading.Timer(90.0 / self.speed, lambda: setattr(r, "humid_boost", 0.0)).start()
        elif what == "fire":
            r.flame = True
        elif what == "fire_out":
            r.flame = False
        elif what == "dry":
            r.soil[0] = 9.0
        elif what in ("bme_dead", "soil1_unplugged", "soil2_unplugged"):
            r.faults.add(what)
        elif what == "repair":
            r.faults.clear()
        elif what == "humidity":
            r.humidity = float(value)
            r.bme_h = float(value)
        elif what == "soil":
            r.soil[0] = float(value)
        else:
            return f"unknown: {what}"
        return "ok"

    def state(self) -> dict:
        r = self.room
        return {"temp": round(r.temp, 2), "humidity": round(r.humidity, 1), "soil": [round(x, 1) for x in r.soil],
                "smoke": round(r.smoke, 2), "flame": r.flame, "faults": sorted(r.faults),
                "relays": {k: getattr(self.outputs, k) for k, _ in PlantOutputs._fields_}, "connected": self.connected}

    def close(self):
        self.stop.set()
        if self.client:
            try:
                self.client.publish("home/node/plant/status", '{"online": false}', qos=1, retain=True).wait_for_publish(2)
            except Exception:
                pass
            self.client.loop_stop()
            self.client.disconnect()


def control_server(board: PlantBoard, port: int) -> ThreadingHTTPServer:
    """A tiny control panel for the tester, on this laptop only: GET /state, POST /inject/<what>[?value=]."""

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.startswith("/state"):
                self._send(200, board.state())
            elif self.path.startswith("/sent"):
                self._send(200, board.sent[-40:])
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            parts = self.path.split("?")[0].strip("/").split("/")
            value = self.path.split("value=")[1] if "value=" in self.path else None
            if len(parts) == 2 and parts[0] == "inject":
                self._send(200, {"result": board.inject(parts[1], value)})
            else:
                self._send(404, {"error": "not found"})

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--login", required=True, type=Path, help="the folder with logins.json and simulator.json (from secure_broker.py setup)")
    p.add_argument("--speed", type=float, default=1.0, help="how fast the ROOM changes (the board's own clock always runs in real time)")
    p.add_argument("--control-port", type=int, default=8770)
    args = p.parse_args()
    board = PlantBoard(args.login, args.speed)
    control_server(board, args.control_port)
    print(f"Plant board simulation running. Control: http://127.0.0.1:{args.control_port}/state  (Ctrl+C to stop)")
    try:
        board.run()
    except KeyboardInterrupt:
        pass
    finally:
        board.close()


if __name__ == "__main__":
    main()
