"""Runs simulator/hardware/e2e_check.py against a SEPARATE stack on other ports, with the working-copy code.

Its own Mosquitto (made by secure_broker.py in iso/mqtt, ports 28883/28884), its own server (port 18500, a new database in
iso/run, a random token, no .env), and its own plant, door and camera simulations (control ports 18770-18772, camera 18081).
Nothing of the running system is used or touched. Stops only what it started. No password or token is printed.

First make the separate broker's logins and certificates (passwords are made for it and never shown):

    backend\\.venv\\Scripts\\python.exe backend\\tools\\secure_broker.py setup --folder <work>\\iso\\mqtt --port 28883 --tls-port 28884
    backend\\.venv\\Scripts\\python.exe docs\\measurements\\final_fixes_2026-12-13_e2e_separate_stack.py . <work>\\iso

The camera simulation runs with ai\\vision\\.venv. Mosquitto must be installed. secure_broker.py starts Mosquitto as its own
process: after the run, stop the one whose command line names <work>\\iso\\mqtt\\mosquitto.conf.
"""
import importlib.util
import json
import os
import secrets
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

REPO = Path(sys.argv[1]).resolve()
ISO = Path(sys.argv[2]).resolve()
MQTT, RUN = ISO / "mqtt", ISO / "run"
PY = REPO / "backend" / ".venv" / "Scripts" / "python.exe"
VISION_PY = REPO / "ai" / "vision" / ".venv" / "Scripts" / "python.exe"
SERVER = "http://127.0.0.1:18500"
RUN.mkdir(parents=True, exist_ok=True)
procs = []


def env(extra=None):
    e = {k: v for k, v in os.environ.items() if not k.startswith("HOME_")}
    return {**e, "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1", **(extra or {})}


def start(name, args, extra=None, cwd=REPO):
    log = open(RUN / f"{name}.log", "w", encoding="utf-8")
    procs.append((name, subprocess.Popen(args, cwd=cwd, env=env(extra), stdout=log, stderr=subprocess.STDOUT)))


def up(url, timeout=40):
    end = time.time() + timeout
    while time.time() < end:
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                return json.loads(r.read() or b"null")
        except Exception:  # noqa: BLE001
            time.sleep(0.5)
    return None


token = secrets.token_urlsafe(24)
(RUN / "test.env").write_text(f"HOME_API_TOKEN={token}\n", encoding="utf-8")
server_env = dict(line.split("=", 1) for line in (MQTT / "server.env").read_text(encoding="utf-8").splitlines() if "=" in line)
try:
    start("broker", [str(PY), "-B", str(REPO / "backend" / "tools" / "secure_broker.py"), "run", "--folder", str(MQTT)])
    time.sleep(3)
    start("server", [str(PY), "-B", "-m", "uvicorn", "app.main:app", "--app-dir", str(REPO / "backend"), "--host", "127.0.0.1",
                     "--port", "18500", "--no-access-log"],
          {**server_env, "HOME_DB_PATH": str(RUN / "e2e.db"), "HOME_API_TOKEN": token, "HOME_MOLD_HOLD_SECONDS": "120",
           "HOME_LLM_ENABLED": "false"}, cwd=RUN)
    health = up(f"{SERVER}/api/health")
    print("server", health, flush=True)
    start("plant", [str(PY), "-B", "simulator/hardware/plant_sim.py", "--login", str(MQTT), "--control-port", "18770"])
    start("door", [str(PY), "-B", "simulator/hardware/door_sim.py", "--login", str(MQTT), "--control-port", "18772"])
    start("cam", [str(VISION_PY), "-B", "simulator/hardware/cam_sim.py", "--login", str(MQTT), "--port", "18081", "--control-port", "18771"])
    print("simulations", bool(up("http://127.0.0.1:18770/state")), bool(up("http://127.0.0.1:18772/")), bool(up("http://127.0.0.1:18771/state")), flush=True)

    spec = importlib.util.spec_from_file_location("e2e_check", REPO / "simulator" / "hardware" / "e2e_check.py")
    e2e = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(e2e)
    e2e.PLANT, e2e.DOOR, e2e.CAM = "http://127.0.0.1:18770", "http://127.0.0.1:18772", "http://127.0.0.1:18771"
    sys.argv = ["e2e_check.py", "--server", SERVER, "--env-file", str(RUN / "test.env"), "--mold-hold", "120"]
    code = 0
    try:
        e2e.main()
    except SystemExit as e:
        code = e.code
    # The access log after the run: each unlock once (app, keypad, fingerprint), and the failed attempts.
    req = urllib.request.Request(f"{SERVER}/api/access?limit=50", headers={"Authorization": f"Bearer {token}"})
    rows = json.loads(urllib.request.urlopen(req).read())
    print("\naccess log, oldest first:", [(r["method"], r["user"], r["success"]) for r in reversed(rows)], flush=True)
    sys.exit(code)
finally:
    for name, p in reversed(procs):
        p.terminate()
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()
