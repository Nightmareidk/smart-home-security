"""Measures when the mold-risk warning comes, on the simulated plant board against the REAL server, broker and alert rules,
with the hold time the server really runs with (120 s). Two experiments, each with several trials:

  A  The method of report_measure.py (R1), as close as possible: the humidity is set to 50 %, the server must read under
     62 % with no risk, 70 s pause, then the humidity is set to 75 % every 2 s through the control port (no humidifier).
  B  End to end: the simulated humidifier relay is switched on through the app API. The room model, the BME680 model, the
     firmware, MQTT and the server do the rest. Nothing is injected. Between trials the fan dries the room.

The one change to the R1 method: report_measure.py asked the server for its state AND its alert list every 2 s (60 a
minute, the server's whole limit for one computer). Here the alert list is asked for only when the server's state shows a
mold risk, and every request to the server goes through a limiter (MAX_PER_MINUTE). The control ports are not limited.

Every value in the result file is marked:
  measured  a server time stamp (the server's clock when a reading or alert arrived), a value read from the server or a
            simulation, a count, or a difference of two server time stamps
  client    a time stamp from this program's clock (same computer, so the same clock as the server's)
  derived   computed from measured values (said how)

    python hardware/mold_trials.py --out ../docs/measurements/mold_trials.json [--experiments AB] [--trials 5] [--hold 120]

The API token is read from the .env file and is never printed or saved.
"""
import argparse
import json
import platform
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path

PLANT = "http://127.0.0.1:8770"
MAX_PER_MINUTE = 40  # of the server's 60: leaves room for the app or anything else on this computer
POLL = 2.0  # seconds between looks at the server's state; must stay well under the 5 s between readings
HUMID_MIN = 70.0
GAP = 7.5  # two readings further apart than this means one was missed (they come every 5 s)


def call(url, method="GET", body=None, token=None, timeout=10):
    data = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"null")


def plant_state():
    return call(f"{PLANT}/state")


def inject(what, value=None):
    return call(f"{PLANT}/inject/{what}" + (f"?value={value}" if value is not None else ""), "POST")


class Server:
    """The server's API, never faster than MAX_PER_MINUTE. A refusal (429) is counted and waited out, never hidden."""

    def __init__(self, base, token):
        self.base, self.token = base, token
        self.sent = deque()
        self.calls = self.refused = 0

    def _call(self, path, method="GET", body=None):
        while True:
            now = time.monotonic()
            while self.sent and now - self.sent[0] > 61:
                self.sent.popleft()
            if len(self.sent) >= MAX_PER_MINUTE:
                time.sleep(61.05 - (now - self.sent[0]))
                continue
            self.sent.append(now)
            self.calls += 1
            try:
                return call(f"{self.base}{path}", method, body, self.token)
            except urllib.error.HTTPError as e:
                if e.code != 429:
                    raise
                self.refused += 1
                time.sleep(5)

    def state(self):
        return self._call("/api/state")

    def alerts(self):
        return self._call("/api/alerts?limit=200")

    def act(self, name, on):
        return self._call(f"/api/actuators/{name}", "POST", {"action": "on" if on else "off"})


class Watch:
    """Looks at the server's state and keeps every new climate reading it sees, by the server's own time stamp."""

    def __init__(self, srv):
        self.srv, self.readings, self.last = srv, [], None

    def poll(self):
        s = self.srv.state()
        self.last = s
        env, ts = s["env"], s["env"].get("ts")
        if ts and (not self.readings or ts > self.readings[-1]["server_ts"]):
            room = plant_state()
            self.readings.append({"server_ts": ts, "humidity": env.get("humidity"), "temp_c": env.get("temp_c"),
                                  "building_seconds_at_poll": s["mold"]["building_seconds"], "risk_at_poll": s["mold"]["risk"],
                                  "polled_at_client": time.time(), "room_humidity": room["humidity"], "room_temp": room["temp"],
                                  "relays": {k: room["relays"][k] for k in ("humidifier", "fan")}})
        return s

    def wait(self, check, timeout):
        end = time.time() + timeout
        while time.time() < end:
            s = self.poll()
            if check(s):
                return True
            time.sleep(POLL)
        return False


def find_warning(srv, since_ts):
    return next((a for a in srv.alerts() if a["type"] == "mold_risk" and a["severity"] == "warning" and a["ts"] >= since_ts), None)


def analyse(readings, t_start, alert, hold):
    """Everything about one trial from what was seen. Returns the trial's numbers, each marked."""
    rs = [r for r in readings if r["server_ts"] >= t_start - 6]  # one reading before the start, to prove nothing was missed
    first_i = next((i for i, r in enumerate(rs) if r["server_ts"] >= t_start and r["humidity"] >= HUMID_MIN), None)
    out = {"first_qualifying_reading_ts": None, "first_qualifying_confirmed": False, "alert_ts": alert["ts"] if alert else None}
    if first_i is None:
        return out
    first = rs[first_i]
    # the reading just before the first qualifying one must be the message just before it, or a damp one could have been missed
    out["first_qualifying_reading_ts"] = first["server_ts"]
    out["first_qualifying_confirmed"] = first_i > 0 and first["server_ts"] - rs[first_i - 1]["server_ts"] < GAP
    out["reading_before_first"] = {k: rs[first_i - 1][k] for k in ("server_ts", "humidity")} if first_i > 0 else None
    if not alert:
        return out
    window = [r for r in rs[first_i:] if r["server_ts"] <= alert["ts"]]
    trigger = window[-1]
    gaps = [round(b["server_ts"] - a["server_ts"], 3) for a, b in zip(window, window[1:])]
    out.update({
        "elapsed_first_reading_to_alert_s": round(alert["ts"] - first["server_ts"], 3),
        "seconds_after_hold": round(alert["ts"] - first["server_ts"] - hold, 3),
        "trigger_reading_ts": trigger["server_ts"],
        "alert_after_trigger_reading_s": round(alert["ts"] - trigger["server_ts"], 4),
        "readings_from_first_to_trigger": len(window),
        "reporting_intervals_s": gaps,
        "no_reading_missed": bool(gaps) and max(gaps) < GAP,
        "interval_mean_s": round(statistics.mean(gaps), 4) if gaps else None,
        "interval_min_s": min(gaps) if gaps else None,
        "interval_max_s": max(gaps) if gaps else None,
        "humidity_min_max_during_hold": [min(r["humidity"] for r in window), max(r["humidity"] for r in window)],
        "temp_min_max_during_hold": [min(r["temp_c"] for r in window), max(r["temp_c"] for r in window)],
        "every_reading_damp_and_warm": all(r["humidity"] >= HUMID_MIN and 20 <= r["temp_c"] <= 30 for r in window),
        # the largest time the server reported as measured before the warning, and the time at the warning: the server's
        # real hold must lie between them
        "server_building_seconds_last_before_alert": max((r["building_seconds_at_poll"] for r in window if not r["risk_at_poll"]), default=None),
        "alert_humidity": alert.get("data", {}).get("humidity") if isinstance(alert.get("data"), dict) else None,
    })
    return out


def experiment_a(srv, hold, trials, log):
    runs = []
    srv.act("humidifier", False)
    srv.act("fan", False)
    for n in range(trials):
        w = Watch(srv)
        inject("humidity", 50)
        settled = w.wait(lambda s: s["env"]["humidity"] < 62 and not s["mold"]["risk"], 40)
        time.sleep(70)  # as in report_measure.py
        t_start = time.time()
        alert = None
        while time.time() - t_start < hold + 60 and alert is None:
            inject("humidity", 75)  # a humidifier that keeps the air damp (report_measure.py's words)
            s = w.poll()
            if s["mold"]["risk"]:
                alert = find_warning(srv, t_start)
            time.sleep(POLL)
        if alert is None:  # one last look: the risk flag could have been missed between two polls
            alert = find_warning(srv, t_start)
        run = {"trial": n + 1, "settled_before_start": settled, "start_client": t_start, "alert_generated": alert is not None,
               "alert": alert, **analyse(w.readings, t_start, alert, hold), "readings": w.readings}
        run["total_from_start_to_alert_s"] = round(alert["ts"] - t_start, 3) if alert else None
        runs.append(run)
        log(f"A{n + 1}: alert {'yes' if alert else 'NO'}  after hold {run.get('seconds_after_hold')} s  "
            f"interval mean {run.get('interval_mean_s')}  confirmed {run['first_qualifying_confirmed']}")
        yield runs
    inject("humidity", 50)


def dry(srv, w, log):
    """Fan on until the server reads under 60 % with no risk, then fan off. The room is then normal again."""
    srv.act("humidifier", False)
    srv.act("fan", True)
    ok = w.wait(lambda s: s["env"]["humidity"] < 60 and not s["mold"]["risk"], 300)
    srv.act("fan", False)
    if not ok:
        log("the room did not dry in 300 s")
    return ok


def experiment_b(srv, hold, trials, log):
    runs = []
    for n in range(trials):
        w = Watch(srv)
        dried = dry(srv, w, log)
        time.sleep(20)
        w.poll()
        start_room = plant_state()
        t_cmd = time.time()
        srv.act("humidifier", True)
        relay_on = None
        alert = None
        while time.time() - t_cmd < hold + 90 and alert is None:
            if relay_on is None and plant_state()["relays"]["humidifier"] == 1:
                relay_on = time.time()
            s = w.poll()
            if s["mold"]["risk"]:
                alert = find_warning(srv, t_cmd)
            time.sleep(POLL)
        if alert is None:
            alert = find_warning(srv, t_cmd)
        srv.act("humidifier", False)
        run = {"trial": n + 1, "dried_before_start": dried, "room_at_start": {k: start_room[k] for k in ("humidity", "temp", "relays")},
               "humidifier_command_client": t_cmd, "humidifier_relay_on_seen_client": relay_on, "alert_generated": alert is not None,
               "alert": alert, **analyse(w.readings, t_cmd, alert, hold), "readings": w.readings}
        run["total_from_humidifier_command_to_alert_s"] = round(alert["ts"] - t_cmd, 3) if alert else None
        if run["first_qualifying_reading_ts"]:
            run["humidifier_command_to_first_qualifying_reading_s"] = round(run["first_qualifying_reading_ts"] - t_cmd, 3)
        runs.append(run)
        log(f"B{n + 1}: alert {'yes' if alert else 'NO'}  after hold {run.get('seconds_after_hold')} s  total {run['total_from_humidifier_command_to_alert_s']} s  "
            f"interval mean {run.get('interval_mean_s')}  confirmed {run['first_qualifying_confirmed']}")
        yield runs
    dry(srv, Watch(srv), log)


def summary(runs, hold):
    ok = [r for r in runs if r["alert_generated"] and r.get("seconds_after_hold") is not None]
    after = [r["seconds_after_hold"] for r in ok]
    elapsed = [r["elapsed_first_reading_to_alert_s"] for r in ok]
    means = [r["interval_mean_s"] for r in ok if r["interval_mean_s"]]
    s = {"trials": len(runs), "alerts_generated": sum(1 for r in runs if r["alert_generated"]),
         "first_reading_confirmed": sum(1 for r in runs if r["first_qualifying_confirmed"]),
         "no_reading_missed": sum(1 for r in ok if r["no_reading_missed"]),
         "all_readings_damp_and_warm": sum(1 for r in ok if r["every_reading_damp_and_warm"])}
    if after:
        s["seconds_after_hold"] = {"min": min(after), "max": max(after), "mean": round(statistics.mean(after), 3)}
        s["elapsed_first_reading_to_alert_s"] = {"min": min(elapsed), "max": max(elapsed), "mean": round(statistics.mean(elapsed), 3)}
        s["within_0_3_s"] = sum(1 for x in after if 0 <= x <= 0.3)
        s["alert_after_trigger_reading_s_max"] = max(r["alert_after_trigger_reading_s"] for r in ok)
    if means:
        m = statistics.mean(means)
        s["interval_mean_s"] = round(m, 4)
        # derived: the warning comes with the first reading at least `hold` after the first damp one
        k = -(-hold // m)
        s["derived_expected_seconds_after_hold"] = {"value": round(k * m - hold, 3), "how": f"ceil({hold}/{m:.4f}) x {m:.4f} - {hold}"}
    totals = [r.get("total_from_humidifier_command_to_alert_s") for r in ok if r.get("total_from_humidifier_command_to_alert_s")]
    if totals:
        s["total_from_humidifier_command_to_alert_s"] = {"min": min(totals), "max": max(totals), "mean": round(statistics.mean(totals), 3)}
    return s


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--server", default="http://127.0.0.1:8000")
    p.add_argument("--env-file", type=Path, default=Path(__file__).resolve().parents[2] / "backend" / ".env")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--experiments", default="AB")
    p.add_argument("--trials", type=int, default=5)
    p.add_argument("--hold", type=float, default=120.0, help="the mold hold time the server runs with (HOME_MOLD_HOLD_SECONDS)")
    a = p.parse_args()
    token = next(ln.split("=", 1)[1].strip() for ln in a.env_file.read_text(encoding="utf-8").splitlines() if ln.startswith("HOME_API_TOKEN="))
    srv = Server(a.server, token)
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=Path(__file__).parent).stdout.strip()
    except OSError:
        commit = None

    def log(msg):
        print(time.strftime("%H:%M:%S"), msg, flush=True)

    R = {"started_client": time.time(), "git_commit": commit, "platform": platform.platform(), "python": sys.version.split()[0],
         "hold_seconds_given": a.hold, "humidity_min": HUMID_MIN, "poll_seconds": POLL, "max_server_requests_per_minute": MAX_PER_MINUTE,
         "marking": {"measured": "server time stamps and values read from the server or the simulations, and differences of server time stamps",
                     "client": "fields ending in _client: this program's clock (same computer as the server)",
                     "derived": "fields starting with derived_"},
         "experiments": {}}

    def save():
        R["server_requests"], R["server_refusals_429"] = srv.calls, srv.refused
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(R, indent=1), encoding="utf-8")

    for name in a.experiments.upper():
        fn = {"A": experiment_a, "B": experiment_b}[name]
        log(f"experiment {name}: {a.trials} trials")
        for runs in fn(srv, a.hold, a.trials, log):
            R["experiments"][name] = {"runs": runs, "summary": summary(runs, a.hold)}
            save()
        log(f"experiment {name} summary: {json.dumps(R['experiments'][name]['summary'])}")
    R["finished_client"] = time.time()
    save()
    log(f"written {a.out}; server requests {srv.calls}, refused {srv.refused}")


if __name__ == "__main__":
    main()
