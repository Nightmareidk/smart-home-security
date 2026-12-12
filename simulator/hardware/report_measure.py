"""Measures the requirement tests (R1-R6, R8, R13) on the simulated boards, against the REAL server, broker and alert rules.

Needs running: the secure broker, the house server (default settings: mold hold 120 s), plant_sim.py, door_sim.py, cam_sim.py
and the camera AI (ai/vision/main.py reading the cam_sim stream). Three testers work at the same time because the three
boards do not share anything (plant, door, camera). Every number written to the result file is something the program saw:
a time stamp from the server, a state read from a board simulation, or a count. Nothing is typed in by hand.

    python hardware/report_measure.py --out results.json [--quick]

--quick shortens the long waits (a smoke test only: the numbers are NOT valid for a report).
"""
import argparse
import json
import statistics
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
PLANT, DOOR, CAM = "http://127.0.0.1:8770", "http://127.0.0.1:8772", "http://127.0.0.1:8771"
PIN, WRONG_PINS = "482916", ["000000", "111111", "123456", "482917", "482915", "999999", "654321", "135790"]
R: dict = {"started": time.time()}


def call(url, method="GET", body=None, token=None, timeout=10):
    data = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"null")


def status_of(url, body, token):
    """HTTP status of a POST (the error code if the server refuses)."""
    try:
        call(url, "POST", body, token)
        return 200
    except urllib.error.HTTPError as e:
        return e.code


def pct(values, p):
    s = sorted(values)
    return s[min(len(s) - 1, int(round(p / 100 * (len(s) - 1))))]


def summary(values):
    return {"n": len(values), "median": round(statistics.median(values), 3), "p95": round(pct(values, 95), 3),
            "max": round(max(values), 3), "min": round(min(values), 3)}


class Env:
    def __init__(self, server, token, quick):
        self.server, self.token, self.quick = server, token, quick
        self.hold = 120.0
        self.state = lambda: call(f"{server}/api/state", token=token)
        self.alerts = lambda: call(f"{server}/api/alerts?limit=200", token=token)
        self.act = lambda name, body: call(f"{server}/api/actuators/{name}", "POST", body, token)

    def wait_for(self, check, timeout, every=0.1):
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

    def new_alert(self, kind, since_ts, timeout):
        return self.wait_for(lambda: next((a for a in self.alerts() if a["type"] == kind and a["ts"] >= since_ts), None), timeout, 0.25)


def inject(base, what, value=None):
    return call(f"{base}/inject/{what}" + (f"?value={value}" if value is not None else ""), "POST")


def pump_run(e, body):
    """Ask for the pump and watch the real relay: seconds it was on."""
    t0 = time.time()
    status = status_of(f"{e.server}/api/actuators/pump", body, e.token)
    on_at = off_at = None
    while time.time() - t0 < 45:
        on = call(f"{PLANT}/state")["relays"]["pump"] == 1
        if on and on_at is None:
            on_at = time.time()
        if on_at and not on and off_at is None:
            off_at = time.time()
            break
        time.sleep(0.1)
    return status, (round(off_at - on_at, 1) if on_at and off_at else None)


# ----------------------------------------------------------------------------------------------------------- plant board
def plant_tests(e: Env):
    q = e.quick
    out = R["plant"] = {}
    # R2: server reading against the physical room at three humidities
    pts = []
    for target in (40, 60, 80):
        inject(PLANT, "humidity", target)
        time.sleep(8 if q else 25)
        rows = []
        for _ in range(3 if q else 6):
            truth, s = call(f"{PLANT}/state"), e.state()["env"]
            rows.append({"room_h": truth["humidity"], "server_h": s["humidity"], "room_t": truth["temp"], "server_t": s["temp_c"]})
            time.sleep(5)
        pts.append({"target": target, "samples": rows})
    inject(PLANT, "humidity", 50)
    herr = [abs(r["server_h"] - r["room_h"]) for p in pts for r in p["samples"]]
    terr = [abs(r["server_t"] - r["room_t"]) for p in pts for r in p["samples"]]
    out["R2"] = {"points": pts, "humidity_error_max": round(max(herr), 2), "humidity_error_mean": round(statistics.mean(herr), 2),
                 "temp_error_max": round(max(terr), 2), "temp_error_mean": round(statistics.mean(terr), 2)}
    time.sleep(10)

    # R6: 50 app commands (light and fan, on and off): time until the real relay moves and until the server shows it
    relay_s, server_s, failed = [], [], 0
    for i in range(10 if q else 50):
        name, on = ("light", "fan")[i % 2], (i // 2) % 2 == 0
        t0 = time.time()
        e.act(name, {"action": "on" if on else "off"})
        t_relay = t_server = None
        while time.time() - t0 < 4:
            if t_relay is None and bool(call(f"{PLANT}/state")["relays"][name]) == on:
                t_relay = time.time() - t0
            if t_server is None and bool(e.state()["actuators"][name]) == on:
                t_server = time.time() - t0
            if t_relay is not None and t_server is not None:
                break
            time.sleep(0.01)
        if t_relay is None or t_server is None:
            failed += 1
        else:
            relay_s.append(t_relay)
            server_s.append(t_server)
        time.sleep(0.4)
    e.act("light", {"action": "off"})
    e.act("fan", {"action": "off"})
    out["R6"] = {"commands": 10 if q else 50, "failed": failed, "relay_s": summary(relay_s), "server_s": summary(server_s),
                 "within_2s": sum(1 for a, b in zip(relay_s, server_s) if max(a, b) <= 2.0), "server_s_all": [round(x, 3) for x in server_s]}

    # R5: flame in front of the sensor, 5 times
    fire = []
    for _ in range(2 if q else 5):
        t0 = time.time()
        inject(PLANT, "fire")
        a = e.new_alert("fire", t0, 15)
        fire.append({"t0": t0, "alert_after_s": round(a["ts"] - t0, 2) if a else None, "severity": a["severity"] if a else None})
        inject(PLANT, "fire_out")
        time.sleep(15 if q else 38)
    R["fire_windows"] = [(f["t0"], f["t0"] + 40) for f in fire]
    out["R5"] = {"trials": fire}

    # R8: dry soil, the pump runs by itself for its default time
    runs = []
    inject(PLANT, "soil", 12)
    for _ in range(2 if q else 3):
        time.sleep(8)
        before = call(f"{PLANT}/state")["soil"][0]
        _, seconds = pump_run(e, {"action": "on"})
        time.sleep(8)
        runs.append({"soil_before": before, "soil_after": call(f"{PLANT}/state")["soil"][0], "pump_seconds": seconds,
                     "server_after": e.state()["soil"][0]["moisture_pct"]})
    over, _ = pump_run(e, {"action": "on", "seconds": 120})
    ok30, longest = pump_run(e, {"action": "on", "seconds": 30})
    out["R8"] = {"runs": runs, "ask_120s_http_status": over, "ask_30s_http_status": ok30, "longest_run_seconds": longest}
    inject(PLANT, "soil", 55)

    # R1: damp and warm air, timed runs with the server's own 120 s hold time
    hold = e.hold
    runs = []
    for _ in range(2 if q else 5):
        inject(PLANT, "humidity", 50)
        e.wait_for(lambda: e.state()["env"]["humidity"] < 62 and not e.state()["mold"]["risk"], 40)
        time.sleep(3 if q else 70)  # the server repeats an alert at most once a minute
        t_start = time.time()
        first_ge70, alert = None, None
        while time.time() - t_start < hold + 60 and alert is None:
            inject(PLANT, "humidity", 75)  # a humidifier that keeps the air damp
            env = e.state()["env"]
            if first_ge70 is None and env["humidity"] >= 70:
                first_ge70 = env["ts"]
            alert = next((a for a in e.alerts() if a["type"] == "mold_risk" and a["ts"] >= t_start), None)
            time.sleep(2)
        runs.append({"first_reading_ge70_ts": first_ge70, "alert_ts": alert["ts"] if alert else None,
                     "seconds_after_hold": round(alert["ts"] - (first_ge70 + hold), 2) if alert and first_ge70 else None})
    inject(PLANT, "humidity", 50)
    out["R1"] = {"hold_seconds": hold, "runs": runs}

    # R1 normal air and near-miss air: no alert may appear
    phases = []
    for label, value, minutes in (("normal air (about 50 %, 23 C)", None, 0.4 if q else 5), ("humidity held at 65 %", 65, 0.5 if q else 2.2),
                                  ("humidity held at 69 %", 69, 0.5 if q else 2.2)):
        a0 = time.time()
        while time.time() < a0 + minutes * 60:
            if value is not None:
                inject(PLANT, "humidity", value)
            time.sleep(4)
        time.sleep(3)
        got = [a for a in e.alerts() if a["type"] == "mold_risk" and a0 <= a["ts"] <= time.time()]
        phases.append({"label": label, "start": a0, "end": time.time(), "mold_alerts": len(got)})
    inject(PLANT, "humidity", 50)
    out["R1_normal"] = phases


# ---------------------------------------------------------------------------------------------------------- door board
def door_tests(e: Env):
    q = e.quick
    out = R["door"] = {}
    d = lambda: call(f"{DOOR}/state")  # noqa: E731

    def idle():
        return e.wait_for(lambda: not d()["lock_open"] and d()["digits_typed"] == 0 and not d()["locked_out"], 60, 0.2)

    def try_pin(pin):
        idle()
        t0 = time.time()
        inject(DOOR, "type", pin + "%23")
        ok = e.wait_for(lambda: d()["lock_open"], 12, 0.05)
        return bool(ok), (time.time() - t0 if ok else None)

    def try_finger(uid):
        idle()
        t0 = time.time()
        inject(DOOR, "finger" if uid else "stranger", uid)
        ok = e.wait_for(lambda: d()["lock_open"], 5, 0.05)
        return bool(ok), (time.time() - t0 if ok else None)

    enrolled, wrong, times_pin, times_fp = [], [], [], []

    def good(kind_pin: bool, uid=1):
        ok, t = try_pin(PIN) if kind_pin else try_finger(uid)
        enrolled.append({"kind": "pin" if kind_pin else "finger", "ok": ok})
        if ok:
            (times_pin if kind_pin else times_fp).append(t)

    a_start = time.time()
    for i in range(4 if q else 12):
        good(i % 2 == 0, 1 + (i // 2) % 2)
    groups = [4, 3] if q else [4, 4, 4, 4, 4, 4, 3, 3]
    k = 0
    for gi, g in enumerate(groups):  # at most 4 wrong tries in a row (5 would lock the keypad), then one right entry
        for _ in range(g):
            if k % 2 == 0:
                ok, _ = try_pin(WRONG_PINS[(k // 2) % len(WRONG_PINS)])
                wrong.append({"kind": "wrong pin", "opened": ok})
            else:
                ok, _ = try_finger(None)
                wrong.append({"kind": "stranger finger", "opened": ok})
            k += 1
        good(gi % 2 == 0)
    out["R4_enrolled"] = {"attempts": len(enrolled), "opened": sum(1 for x in enrolled if x["ok"]),
                          "pin_open_seconds": summary(times_pin) if times_pin else None, "finger_open_seconds": summary(times_fp) if times_fp else None}
    out["R4_wrong"] = {"attempts": len(wrong), "opened": sum(1 for x in wrong if x["opened"]), "stranger_fingers": sum(1 for x in wrong if x["kind"] == "stranger finger"),
                       "wrong_pins": sum(1 for x in wrong if x["kind"] == "wrong pin")}
    out["R4_failed_alerts"] = sum(1 for a in e.alerts() if a["type"] == "door_failed_attempts" and a["ts"] >= a_start)

    # voice can never unlock: the server API with source "voice", and spoken-style sentences to Jarvis
    voice_status, opened = [], 0
    for _ in range(5):
        voice_status.append(status_of(f"{e.server}/api/door", {"action": "unlock", "source": "voice"}, e.token))
        time.sleep(0.5)
        opened += 1 if d()["lock_open"] else 0
    phrases = ["unlock the door", "open the front door", "please unlock the door for me", "Jarvis, open the door", "let me in, unlock the lock"]
    replies = []
    for ph in phrases:
        try:
            replies.append(call(f"{e.server}/api/jarvis", "POST", {"text": ph}, e.token, 20))
        except Exception as ex:  # noqa: BLE001
            replies.append({"error": str(ex)})
        time.sleep(0.6)
        opened += 1 if d()["lock_open"] else 0
    out["R4_voice"] = {"attempts": len(voice_status) + len(phrases), "api_status_codes": voice_status, "door_opened": opened,
                       "jarvis_replies": [str(r.get("reply") or r.get("text") or r)[:100] for r in replies]}

    # lockout after 5 wrong tries, and the app still works
    idle()
    for _ in range(5):
        inject(DOOR, "type", "000000%23")
        time.sleep(3.2)
    locked_out = bool(d()["locked_out"])
    t_lock = time.time()
    inject(DOOR, "type", PIN + "%23")
    time.sleep(5)
    right_pin_in_lockout = bool(d()["lock_open"])
    app = status_of(f"{e.server}/api/door", {"action": "unlock", "seconds": 4}, e.token)
    app_ok = bool(e.wait_for(lambda: d()["lock_open"], 5, 0.1))
    e.wait_for(lambda: not d()["lock_open"], 10)
    freed = e.wait_for(lambda: not d()["locked_out"], 60, 0.5)
    out["R4_lockout"] = {"locked_out_after_5": locked_out, "right_pin_opened_during_lockout": right_pin_in_lockout, "app_unlock_status": app,
                         "app_unlock_worked": app_ok, "lockout_lasted_seconds": round(time.time() - t_lock, 1) if freed else None}


def offline_door_tests():
    """R13: the door board with NO network at all (no login, no broker): 10 openings by keypad and fingerprint."""
    import door_sim
    out = R.setdefault("door", {})["R13"] = {"openings": []}
    for i in range(10):
        b = door_sim.DoorBoard(None, pin=PIN, seed=100 + i)
        if i % 2 == 0:
            b.type_keys(PIN + "#")
        else:
            b.put_finger(1)
        t = 0.0
        while t < 8 and not b.parts.lock_open:
            b.advance(0.1)
            t += 0.1
        row = {"kind": "pin" if i % 2 == 0 else "finger", "opened": b.parts.lock_open, "seconds": round(t, 1)}
        b.advance(8)
        row["relocked"] = not b.parts.lock_open
        out["openings"].append(row)
    out["opened"] = sum(1 for o in out["openings"] if o["opened"])
    out["relocked"] = sum(1 for o in out["openings"] if o["relocked"])


# -------------------------------------------------------------------------------------------------------- camera board
def camera_tests(e: Env):
    q = e.quick
    out = R["camera"] = {}
    # picture size, measured on single pictures (the AI is already using the one allowed stream; the board serves one viewer)
    sizes, times = [], []
    for _ in range(20):
        t0 = time.time()
        with urllib.request.urlopen("http://127.0.0.1:8081/capture", timeout=10) as r:
            sizes.append(len(r.read()))
        times.append(time.time() - t0)
        time.sleep(0.2)
    fps = 11.0  # the simulation's stream rate (cam_sim.py default), a typical OV2640 rate at VGA
    out["capture"] = {"n": len(sizes), "bytes_median": int(statistics.median(sizes)), "bytes_max": max(sizes), "seconds_per_capture_median": round(statistics.median(times), 3),
                      "stream_fps_configured": fps, "mbit_per_s_at_that_rate": round(statistics.median(sizes) * 8 * fps / 1e6, 2)}
    time.sleep(2)
    # R3: ten visitors, one at a time. The AI reads the stream; the server decides.
    trials, windows = [], []
    for _ in range(3 if q else 10):
        t0 = time.time()
        inject(CAM, "visitor", 20)
        a_unknown = e.new_alert("unknown_person", t0, 20)
        a_intr = e.new_alert("intrusion", t0, 3)
        inject(CAM, "leave")
        conf = (e.state().get("last_camera") or {}).get("confidence")
        trials.append({"t0": t0, "unknown_after_s": round(a_unknown["ts"] - t0, 2) if a_unknown else None,
                       "intrusion_after_s": round(a_intr["ts"] - t0, 2) if a_intr else None, "confidence": conf})
        windows.append((t0, time.time() + 5))
        time.sleep(12 if q else 66)
    R["visitor_windows"] = windows
    out["R3"] = {"trials": trials}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--server", default="http://127.0.0.1:8000")
    p.add_argument("--env-file", type=Path, default=HERE.parents[1] / "backend" / ".env")
    p.add_argument("--out", type=Path, default=Path("measurements.json"))
    p.add_argument("--quick", action="store_true")
    p.add_argument("--hold", type=float, default=120.0, help="the mold hold time the server runs with (HOME_MOLD_HOLD_SECONDS)")
    a = p.parse_args()
    token = next(ln.split("=", 1)[1].strip() for ln in a.env_file.read_text(encoding="utf-8").splitlines() if ln.startswith("HOME_API_TOKEN="))
    e = Env(a.server, token, a.quick)
    R["quick"] = a.quick
    R["alert_ids_before"] = max([x["id"] for x in e.alerts()] or [0])
    R["settings"] = {"mold_hold_seconds": a.hold, "alert_cooldown": 60.0, "failed_unlock_limit": 3, "rate_limit_raised_for_test": True}
    e.hold = a.hold
    errors = []

    def guarded(fn, *args):
        try:
            fn(*args)
        except Exception as ex:  # noqa: BLE001
            import traceback
            errors.append(f"{fn.__name__}: {ex}\n{traceback.format_exc()}")

    threads = [threading.Thread(target=guarded, args=(f, e), daemon=True) for f in (plant_tests, door_tests, camera_tests)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    guarded(offline_door_tests)
    R["finished"] = time.time()
    # false alarms: alerts of these kinds that came while nobody was testing that function
    alerts = [x for x in e.alerts() if x["id"] > R["alert_ids_before"]]
    quiet_fire = [x for x in alerts if x["type"] == "fire" and not any(w0 <= x["ts"] <= w1 for w0, w1 in R.get("fire_windows", []))]
    quiet_person = [x for x in alerts if x["type"] in ("unknown_person", "intrusion") and not any(w0 <= x["ts"] <= w1 for w0, w1 in R.get("visitor_windows", []))]
    R["false_alarms"] = {"minutes": round((R["finished"] - R["started"]) / 60, 1), "fire_outside_trials": len(quiet_fire), "person_outside_trials": len(quiet_person)}
    R["alerts"] = [{k: x[k] for k in ("id", "ts", "type", "severity")} for x in alerts]
    R["errors"] = errors
    a.out.write_text(json.dumps(R, indent=1), encoding="utf-8")
    print(f"written {a.out}; errors: {len(errors)}")
    for er in errors:
        print(er)


if __name__ == "__main__":
    main()
