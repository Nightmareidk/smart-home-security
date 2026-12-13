"""End-to-end check of the hardware-level simulations against the REAL server, broker and rules.

Needs running: the secure broker, the house server (backend), plant_sim.py and cam_sim.py. It acts like the app (it uses the
server's own API) and like a tester standing in the room (it uses the simulations' control ports), then checks that what
the server and the alerts show matches what physically happened. Nothing is faked between the board logic and the server.

    python hardware/e2e_check.py [--server http://127.0.0.1:8000] [--env-file ../backend/.env] [--mold-hold 120]

The API token is read from the .env file and is never printed.
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

PLANT = "http://127.0.0.1:8770"
DOOR = "http://127.0.0.1:8772"
DOOR_PIN = "482916"  # the simulation's own PIN (door_sim.py --pin), not a real one
CAM = "http://127.0.0.1:8771"
MOLD_MARGIN = 30.0  # seconds beyond the hold: the sensor reaching 70 % (~10 s), the next reading (5 s), polling (2 s), spare
results: list[tuple[str, bool, str]] = []


def call(url: str, method="GET", body=None, token=None):
    data = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read() or b"null")


def wait_for(check, timeout: float, every: float = 0.5):
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = check()
            if v:
                return v
        except Exception:  # noqa: BLE001
            pass
        time.sleep(every)
    return None


def record(name: str, ok: bool, detail: str = ""):
    results.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--server", default="http://127.0.0.1:8000")
    p.add_argument("--env-file", type=Path, default=Path(__file__).resolve().parents[2] / "backend" / ".env")
    p.add_argument("--mold-hold", type=float, default=120.0, help="the mold hold time the server runs with (HOME_MOLD_HOLD_SECONDS)")
    a = p.parse_args()
    token = next((ln.split("=", 1)[1].strip() for ln in a.env_file.read_text(encoding="utf-8").splitlines() if ln.startswith("HOME_API_TOKEN=")), None)
    if not token:
        sys.exit("No HOME_API_TOKEN in the env file.")
    state = lambda: call(f"{a.server}/api/state", token=token)  # noqa: E731
    act = lambda name, body: call(f"{a.server}/api/actuators/{name}", "POST", body, token)  # noqa: E731
    inject = lambda what, v=None: call(f"{PLANT}/inject/{what}" + (f"?value={v}" if v is not None else ""), "POST")  # noqa: E731
    alerts_all = lambda: call(f"{a.server}/api/alerts?limit=200", token=token)  # noqa: E731
    base_id = max([x["id"] for x in alerts_all()] or [0])  # only alerts created DURING this check count
    alerts = lambda: [x for x in alerts_all() if x["id"] > base_id]  # noqa: E731

    s = wait_for(lambda: (lambda x: x if x["env"] and x["soil"] and x["fire"] else None)(state()), 40)
    record("server receives temperature, humidity, soil and fire from the plant board", bool(s))
    if not s:
        sys.exit(1)
    truth = call(f"{PLANT}/state")
    record("server's temperature matches the physical room (within 0.6 C)", abs(s["env"]["temp_c"] - truth["temp"]) < 0.6,
           f"room {truth['temp']}, server {s['env']['temp_c']}")
    record("server's humidity matches the physical room (within 2 %)", abs(s["env"]["humidity"] - truth["humidity"]) < 2.0,
           f"room {truth['humidity']}, server {s['env']['humidity']}")
    record("plant and camera boards show online", s["nodes"]["plant"] and s["nodes"]["cam"], str(s["nodes"]))

    # the app switches the light on: command -> board -> relay -> state message -> server
    act("light", {"action": "on"})
    ok = wait_for(lambda: call(f"{PLANT}/state")["relays"]["light"] == 1 and state()["actuators"]["light"], 8)
    record("app 'light on' reaches the relay and the server sees the board's confirmation", bool(ok))
    # two claps toggle it off, and the server learns from the normal state message
    inject("clap")
    ok = wait_for(lambda: call(f"{PLANT}/state")["relays"]["light"] == 0 and not state()["actuators"]["light"], 10)
    record("two claps switch the light and the server follows", bool(ok))

    # the pump
    before = state()["soil"][0]["moisture_pct"]
    act("pump", {"action": "on", "seconds": 10})
    on = wait_for(lambda: call(f"{PLANT}/state")["relays"]["pump"] == 1, 5)
    off = wait_for(lambda: call(f"{PLANT}/state")["relays"]["pump"] == 0, 16)
    after = wait_for(lambda: (lambda v: v if v > before + 4 else None)(state()["soil"][0]["moisture_pct"]), 12)
    record("pump runs, stops by itself, and plant 1's moisture rises on the server", bool(on and off and after), f"{before} -> {after}")

    # mold: humidifier on until the rule fires. The server's hold starts at the first reading of 70 % or more (about 10 s
    # after this, the sensor follows the room slowly), and it can only raise the warning when a reading arrives (every 5 s).
    # So the wait is the hold plus a margin. Only the warning counts: "back to safe levels" has the same type.
    inject("humidity", 66)
    act("humidifier", {"action": "on"})
    t_mold = time.time()
    mold = wait_for(lambda: any(x["type"] == "mold_risk" and x["severity"] == "warning" for x in alerts()), a.mold_hold + MOLD_MARGIN, 2)
    srv = state()
    record("humid and warm air raises a mold-risk alert", bool(mold),
           f"after {time.time() - t_mold:.0f} s (hold {a.mold_hold:.0f} s); server: humidity {srv['env'].get('humidity')}, "
           f"{srv['env'].get('temp_c')} C, damp and warm for {srv['mold']['building_seconds']} s, risk {srv['mold']['risk']}; "
           f"room humidity {call(f'{PLANT}/state')['humidity']}")
    act("humidifier", {"action": "off"})
    act("fan", {"action": "on"})
    drier = wait_for(lambda: call(f"{PLANT}/state")["humidity"] < 60, 150, 2)
    act("fan", {"action": "off"})
    record("the fan dries the air again", bool(drier))

    # dry plant. The server repeats the same alert at most every 5 minutes, so a second run right away may find the first
    # run's alert: that is counted, and said so.
    inject("soil", 60)
    time.sleep(12)
    inject("soil", 8)
    dry = wait_for(lambda: any(x["type"] == "plant_dry" for x in alerts()), 40, 2)
    note = ""
    if not dry:
        dry = any(x["type"] == "plant_dry" and time.time() - float(x.get("ts", 0)) < 300 for x in alerts_all())
        note = "(raised less than 5 minutes ago, so the server did not repeat it)"
    record("a dry plant raises a thirsty-plant alert", bool(dry), note)
    inject("soil", 55)

    # fire
    inject("fire")
    fire = wait_for(lambda: any(x["type"] == "fire" for x in alerts()), 40, 1)
    record("flame and smoke raise a fire alert", bool(fire))
    sounding = wait_for(lambda: call(f"{DOOR}/")["buzzer"] and state()["actuators"].get("buzzer") is True, 10)
    record("S06: the fire alert sounds the door board's buzzer by itself, and the server sees it on", bool(sounding))
    inject("fire_out")

    # a dead BME680 must make the server stop trusting the room, not keep old numbers as new
    t_before = state()["env"]["ts"]
    inject("bme_dead")
    time.sleep(25)
    t_after = state()["env"]["ts"]
    record("with the BME680 dead, no new environment readings arrive (nothing invented)", t_after == t_before)
    call(f"{PLANT}/inject/repair", "POST")

    # camera board offline
    call(f"{CAM}/inject/offline", "POST")
    off = wait_for(lambda: state()["nodes"]["cam"] is False, 10)
    call(f"{CAM}/inject/online", "POST")
    back = wait_for(lambda: state()["nodes"]["cam"] is True, 10)
    record("the camera going offline and back is shown on the server", bool(off and back))

    # ---- the door: the app, the keypad and the fingerprint sensor ------------------------------------------------------
    d = lambda: call(f"{DOOR}/")  # noqa: E731
    dinject = lambda what, v=None: call(f"{DOOR}/inject/{what}" + (f"?value={v}" if v is not None else ""), "POST")  # noqa: E731
    access = lambda: call(f"{a.server}/api/access", token=token)  # noqa: E731
    call(f"{a.server}/api/door", "POST", {"action": "unlock", "seconds": 6}, token)
    ok = wait_for(lambda: d()["lock_open"] and state()["door"]["locked"] is False, 6)
    record("app 'unlock' moves the relay and lock, and the server shows the door open", bool(ok))
    ok = wait_for(lambda: not d()["lock_open"] and state()["door"]["locked"] is True, 12)
    record("the door locks itself again after the time the app asked for", bool(ok))

    n0 = len(access())
    dinject("type", DOOR_PIN + "%23")
    ok = wait_for(lambda: d()["lock_open"] and state()["door"]["locked"] is False, 8)
    log = access()
    record("the right keypad PIN opens the door and the access log records it", bool(ok) and len(log) > n0 and log[0]["method"] == "keypad" and log[0]["success"], str(log[0] if log else ""))
    wait_for(lambda: not d()["lock_open"], 12)

    n0 = len(access())
    for _ in range(4):
        dinject("finger", 1)
        if wait_for(lambda: d()["lock_open"], 4):
            break
    log = access()
    record("an enrolled finger opens the door and the log names the user", bool(d()["lock_open"]) and log[0]["method"] == "fingerprint" and log[0]["user"] == "sara", str(log[0] if log else ""))
    wait_for(lambda: not d()["lock_open"], 12)
    time.sleep(2)

    before = [x["id"] for x in alerts_all()]
    for _ in range(3):
        dinject("type", "000000%23")
        time.sleep(3)
    ok = wait_for(lambda: any(x["type"] == "door_failed_attempts" and x["id"] not in before for x in alerts_all()), 15, 1)
    record("three wrong PINs raise a failed-attempts alert and the door stays locked", bool(ok) and not d()["lock_open"])
    dinject("type", "000000%23")
    time.sleep(3)
    dinject("type", "000000%23")
    time.sleep(3)
    ok = wait_for(lambda: d()["locked_out"], 6)
    dinject("type", DOOR_PIN + "%23")
    time.sleep(4)
    record("after 5 wrong tries the keypad is locked out, even for the right PIN", bool(ok) and not d()["lock_open"])
    call(f"{a.server}/api/door", "POST", {"action": "unlock", "seconds": 5}, token)
    ok = wait_for(lambda: d()["lock_open"], 6)
    record("the app can still unlock during a keypad lockout", bool(ok))
    wait_for(lambda: not d()["lock_open"], 10)

    # S06: the alarm from the fire (and any failed attempts while armed) may only be silenced when everything is safe
    # again: the fire is out (new readings) and every open critical alert has been seen ("Got it" in the app).
    def silence():
        req = urllib.request.Request(f"{a.server}/api/alarm/silence", data=json.dumps({"confirm": True}).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code
    critical = call(f"{a.server}/api/alerts/critical?limit=200", token=token)
    # A timed "on" from the app would stop the alarm early (the board stops at the end of the last "on"), so it counts as
    # silencing: while a critical alert is open it is refused, and the alarm keeps sounding.
    try:
        act("buzzer", {"action": "on", "seconds": 4})
        refused = False
    except Exception as e:  # noqa: BLE001
        refused = "403" in str(e)
    time.sleep(5)
    record("S06: while a critical alert is open, the app cannot cut the alarm short, and the door buzzer keeps sounding",
           critical["total"] > 0 and refused and d()["buzzer"], f"{critical['total']} open critical alerts")
    record("S06: the alarm cannot be silenced while a critical alert is open", silence() == 409 and d()["buzzer"])
    while critical["alerts"]:
        for alert in critical["alerts"]:
            call(f"{a.server}/api/alerts/{alert['id']}/ack", "POST", token=token)
        critical = call(f"{a.server}/api/alerts/critical?limit=200", token=token)
    code = silence()
    off = wait_for(lambda: not d()["buzzer"] and state()["actuators"].get("buzzer") is False, 10)
    record("S06: once the fire is out and the alerts are seen, the alarm can be silenced and the buzzer stops", code == 200 and bool(off),
           f"HTTP {code}")

    bad = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(bad)} of {len(results)} checks passed.")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
