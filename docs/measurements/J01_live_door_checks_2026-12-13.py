"""J01 live verification against the RUNNING server, broker and door simulator.

Read-only MQTT listener (login sim-door, which may only READ home/door/command), own client id. Publishes nothing.
The API token and MQTT password are read from files and never printed.

Needs running: the secure broker, the house server, and simulator/hardware/door_sim.py. Run with the backend's Python:

    backend\\.venv\\Scripts\\python.exe docs\\measurements\\J01_live_door_checks_2026-12-13.py [--login <folder with logins.json>] [--env-file backend\\.env]
"""
import argparse
import json
import os
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import paho.mqtt.client as mqtt

SERVER = "http://127.0.0.1:8000"
DOOR = "http://127.0.0.1:8772"
PIN = "482916"  # the simulation's own PIN (door_sim.py default), not a real one
# Defaults: the folder backend/tools/secure_broker.py makes, and this repository's backend/.env (as e2e_check.py).
_args = argparse.ArgumentParser()
_args.add_argument("--login", type=Path, default=Path(os.environ.get("LOCALAPPDATA", Path.home())) / "jarvis-data" / "mqtt")
_args.add_argument("--env-file", type=Path, default=Path(__file__).resolve().parents[2] / "backend" / ".env")
_a = _args.parse_args()
LOGIN = _a.login
ENV = _a.env_file
TOKEN = next(ln.split("=", 1)[1].strip() for ln in ENV.read_text(encoding="utf-8").splitlines() if ln.startswith("HOME_API_TOKEN="))
results = []


def record(name, ok, detail=""):
    results.append((name, ok))
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}", flush=True)


def call(url, method="GET", body=None, token=True):
    data = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    if token:
        req.add_header("Authorization", f"Bearer {TOKEN}")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def wait_for(check, timeout, every=0.2):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if check():
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(every)
    return False


# ---- read-only listener on the door command topic ---------------------------------------------------------------------
settings = json.loads((LOGIN / "simulator.json").read_text(encoding="utf-8"))
logins = json.loads((LOGIN / "logins.json").read_text(encoding="utf-8"))
seen, subscribed = [], threading.Event()
c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="j01-verify-listener")
c.username_pw_set("sim-door", logins["sim-door"])
if settings.get("tls"):
    c.tls_set(ca_certs=settings["ca_file"], cert_reqs=ssl.CERT_REQUIRED)  # as door_sim.py does
c.on_connect = lambda cl, u, f, rc, p=None: cl.subscribe("home/door/command", qos=1)
c.on_subscribe = lambda *a: subscribed.set()
c.on_message = lambda cl, u, m: seen.append((time.time(), m.topic, m.payload.decode()))
c.connect(settings["host"], settings["port"])
c.loop_start()
if not subscribed.wait(10):
    sys.exit("listener could not subscribe")
print("listener subscribed to home/door/command (read-only login)", flush=True)

# ---- watch the simulated lock continuously ----------------------------------------------------------------------------
opened, watching = [], threading.Event()


def watch():
    while not watching.is_set():
        try:
            if call(f"{DOOR}/state", token=False)[1]["lock_open"]:
                opened.append(time.time())
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.1)


door = lambda: call(f"{DOOR}/state", token=False)[1]  # noqa: E731
access = lambda: call(f"{SERVER}/api/access?limit=200")[1]  # noqa: E731
people = lambda: call(f"{SERVER}/api/state")[1].get("people")  # noqa: E731

if not wait_for(lambda: not door()["lock_open"], 15):
    sys.exit("door simulator is not locked; not starting")
log0, people0, state0 = access(), people(), call(f"{SERVER}/api/state")[1]["door"]
print(f"before: door {state0}, access rows {len(log0)}, newest {log0[0] if log0 else None}", flush=True)
print(f"before: people {json.dumps(people0)}", flush=True)

# ---- 1. refused unlocks: face (with and without a name), voice ---------------------------------------------------------
t = threading.Thread(target=watch, daemon=True)
t.start()
start = time.time()
for body in ({"action": "unlock", "source": "face", "user": "sara"},
             {"action": "unlock", "source": "face", "user": "sara", "seconds": 30},
             {"action": "unlock", "source": "face"},
             {"action": "unlock", "source": "voice"}):
    code, resp = call(f"{SERVER}/api/door", "POST", body)
    record(f"POST /api/door {json.dumps(body)} is refused", code == 403, f"HTTP {code}: {resp.get('detail') if isinstance(resp, dict) else resp}")
time.sleep(5)  # longer than any publish could take to arrive
watching.set()
t.join()
record("no message on home/door/command after the refused requests", not [s for s in seen if s[0] >= start], str(seen))
record("door simulator never opened during the refused requests (polled every 0.1 s)", not opened)
log1 = access()
record("access log unchanged (no face, voice or app row added)", log1 == log0, f"rows {len(log0)} -> {len(log1)}")
record("server still shows the door locked", call(f"{SERVER}/api/state")[1]["door"].get("locked") is True)
record("presence unchanged (sara not marked home by the refused request)", people() == people0, json.dumps(people()))

# ---- 2. positive control and legitimate paths --------------------------------------------------------------------------
n = len(seen)
code, resp = call(f"{SERVER}/api/door", "POST", {"action": "unlock", "seconds": 5})
got = wait_for(lambda: len(seen) > n, 5)
record("positive control: app unlock IS published (so the listener really sees commands)", code == 200 and got, f"HTTP {code}, {seen[n:]}")
ok = wait_for(lambda: door()["lock_open"], 6)
log = access()
record("app unlock opens the simulated lock and logs method 'app'", ok and log[0]["method"] == "app" and log[0]["success"], str(log[0]))
record("door locks itself again after the app's time", wait_for(lambda: not door()["lock_open"], 12))

time.sleep(2)
n0 = len(access())
call(f"{DOOR}/inject/type?value={PIN}%23", "POST", token=False)
ok = wait_for(lambda: door()["lock_open"], 8)
log = access()
record("right keypad PIN opens the lock and logs method 'keypad'", ok and len(log) > n0 and log[0]["method"] == "keypad" and log[0]["success"], str(log[0]))
wait_for(lambda: not door()["lock_open"], 12)

time.sleep(2)
n0 = len(access())
for _ in range(4):  # the simulated sensor rejects an enrolled finger 3 times in 100
    call(f"{DOOR}/inject/finger?value=1", "POST", token=False)
    if wait_for(lambda: door()["lock_open"], 4):
        break
log = access()
record("enrolled finger opens the lock and logs 'fingerprint' with the user", door()["lock_open"] and log[0]["method"] == "fingerprint" and log[0]["success"], str(log[0]))
record("door locks itself again after the fingerprint", wait_for(lambda: not door()["lock_open"], 12))
new = [r for r in access() if r["ts"] >= start]
record("rows added during this run: none with method face; only app, keypad, fingerprint", not any(r["method"] == "face" for r in new) and {r["method"] for r in new} <= {"app", "keypad", "fingerprint"}, str([(r["method"], r["user"], r["success"]) for r in new]))

c.loop_stop()
c.disconnect()
bad = [r for r in results if not r[1]]
print(f"\n{len(results) - len(bad)} of {len(results)} checks passed.")
sys.exit(1 if bad else 0)
