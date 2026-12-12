"""Repeats three measurements of report_measure.py whose first version had a test mistake, and merges them into the result file.

1. R2 humidity accuracy: the room model slowly returns to 49 %, so the first version never held 60 % and 80 %.
   Here the humidity is set again every 2 s (the same way the R1 test holds it), so the room really stays at the target.
2. R4 voice: the first version looked at the lock while it was still open from the earlier PIN test (the lock stays open 5 s).
   Here the test first waits until the door is locked and idle, and counts only a door that opens by itself.
3. R8 time limit: the first version did not record how long the pump ran after a request for 120 s.

    python hardware/report_measure_fix.py --in measurements.json --out measurements_final.json
"""
import argparse
import json
import time
from pathlib import Path

import report_measure as m
from report_measure import DOOR, PLANT, PIN, call, inject, status_of


def r2(e):
    pts = []
    for target in (40, 60, 80):
        end = time.time() + 30  # settle: the BME680 model needs time to follow the room
        while time.time() < end:
            inject(PLANT, "humidity", target)
            time.sleep(2)
        rows = []
        for _ in range(6):
            for _ in range(2):
                inject(PLANT, "humidity", target)
                time.sleep(2.5)
            truth, s = call(f"{PLANT}/state"), e.state()["env"]
            rows.append({"room_h": truth["humidity"], "server_h": s["humidity"], "room_t": truth["temp"], "server_t": s["temp_c"]})
        pts.append({"target": target, "samples": rows})
    inject(PLANT, "humidity", 50)
    herr = [abs(r["server_h"] - r["room_h"]) for p in pts for r in p["samples"]]
    terr = [abs(r["server_t"] - r["room_t"]) for p in pts for r in p["samples"]]
    return {"points": pts, "humidity_error_max": round(max(herr), 2), "humidity_error_mean": round(sum(herr) / len(herr), 2),
            "temp_error_max": round(max(terr), 2), "temp_error_mean": round(sum(terr) / len(terr), 2)}


def voice(e):
    d = lambda: call(f"{DOOR}/state")  # noqa: E731
    e.wait_for(lambda: not d()["lock_open"] and d()["digits_typed"] == 0 and not d()["locked_out"], 60, 0.2)
    time.sleep(1)
    statuses, opened, replies = [], 0, []
    for _ in range(5):
        statuses.append(status_of(f"{e.server}/api/door", {"action": "unlock", "source": "voice"}, e.token))
        time.sleep(0.6)
        opened += 1 if d()["lock_open"] else 0
    for ph in ["unlock the door", "open the front door", "please unlock the door for me", "Jarvis, open the door", "let me in, unlock the lock"]:
        try:
            replies.append(call(f"{e.server}/api/jarvis", "POST", {"text": ph}, e.token, 20))
        except Exception as ex:  # noqa: BLE001
            replies.append({"error": str(ex)})
        time.sleep(0.8)
        opened += 1 if d()["lock_open"] else 0
    return {"attempts": 10, "api_status_codes": statuses, "door_opened": opened,
            "jarvis_replies": [str(r.get("reply") or r.get("text") or r)[:100] for r in replies]}


def pump_limit(e):
    e.wait_for(lambda: call(f"{PLANT}/state")["relays"]["pump"] == 0, 40, 0.2)
    status, seconds = m.pump_run(e, {"action": "on", "seconds": 120})
    e.wait_for(lambda: call(f"{PLANT}/state")["relays"]["pump"] == 0, 40, 0.2)
    status2, seconds2 = m.pump_run(e, {"action": "on", "seconds": 30})
    return {"ask_120s_http_status": status, "ask_120s_pump_seconds": seconds, "ask_30s_http_status": status2, "ask_30s_pump_seconds": seconds2}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--in", dest="inp", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--server", default="http://127.0.0.1:8000")
    p.add_argument("--env-file", type=Path, default=Path(__file__).resolve().parents[2] / "backend" / ".env")
    a = p.parse_args()
    token = next(ln.split("=", 1)[1].strip() for ln in a.env_file.read_text(encoding="utf-8").splitlines() if ln.startswith("HOME_API_TOKEN="))
    e = m.Env(a.server, token, False)
    M = json.loads(a.inp.read_text(encoding="utf-8"))
    M["plant"]["R2_first_try"] = M["plant"]["R2"]
    M["door"]["R4_voice_first_try"] = M["door"]["R4_voice"]
    M["plant"]["R2"] = r2(e)
    M["door"]["R4_voice"] = voice(e)
    lim = pump_limit(e)
    M["plant"]["R8"].update(lim)
    M["plant"]["R8"]["longest_run_seconds"] = max(x for x in (lim["ask_120s_pump_seconds"], lim["ask_30s_pump_seconds"], M["plant"]["R8"]["longest_run_seconds"]) if x)
    inject(PLANT, "soil", 55)
    M["rerun"] = ["R2", "R4_voice", "R8 limit"]
    a.out.write_text(json.dumps(M, indent=1), encoding="utf-8")
    print("written", a.out)
    print(json.dumps({"R2": {k: M["plant"]["R2"][k] for k in ("humidity_error_max", "humidity_error_mean", "temp_error_max")}, "voice": M["door"]["R4_voice"]["door_opened"], "R8": lim}))


if __name__ == "__main__":
    main()
