"""The real speech pipeline with SYNTHETIC speech (Piper's voice), never presented as a person. Not a test of R7/R4: those
need real people (docs/VOICE_TESTS.md). Run by the voice program's own Python, against a running house server:

    $env:JARVIS_SERVER = "http://127.0.0.1:8000"; $env:HOME_API_TOKEN = "..."
    .venv\\Scripts\\python.exe tests\\synthetic_voice_run.py

For every sentence of tests/voice_checklist.json: Piper says it (synthetic audio, in memory only), the wake word and
Whisper hear it, the house server answers (with one conversation, like voice.py), and Piper makes the spoken reply
(not played). Writes a JSON report next to the given --out path. No audio is saved.
"""
import argparse
import ctypes
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from server import ID  # noqa: E402
from speech import SAMPLE_RATE, Speaker, Transcriber, WakeWord, resample  # noqa: E402
from voice import heard_nothing  # noqa: E402

BLOCK = 1280
# What each R7 item must give (intent, and for a command the board's confirmation).
EXPECT = {**{n: ("actuator", "confirmed") for n in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 14, 15, 16, 17, 37, 40)},
          11: ("water", "confirmed"), 12: ("door_lock", "confirmed"), 13: ("armed", None),
          18: ("ask_env", None), 19: ("ask_env", None), 20: ("ask_env", None), 21: ("ask_plants", None), 22: ("ask_door", None),
          23: ("ask_security", None), 24: ("ask_safety", None), 25: ("ask_alerts", None), 26: ("ask_devices", None),
          27: ("ask_device", None), 28: ("ask_device", None), 29: ("ask_history", None), 30: ("ask_history", None),
          31: ("ask_history", None), 32: ("ask_history", None), 33: ("ask_mold", None), 34: ("ask_people", None),
          35: ("ask_status", None), 36: ("propose", None), 38: ("propose", None), 39: ("propose", None)}


def ram_mb() -> float:
    class C(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("f", ctypes.c_ulong), ("peak", ctypes.c_size_t), ("work", ctypes.c_size_t),
                    *[(f"x{i}", ctypes.c_size_t) for i in range(6)]]
    c = C()
    c.cb = ctypes.sizeof(C)
    k, p = ctypes.windll.kernel32, ctypes.windll.psapi
    k.GetCurrentProcess.restype = ctypes.c_void_p
    p.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(C), ctypes.c_ulong]
    p.GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return round(c.work / 2**20, 1)


def post(server, token, body):
    req = urllib.request.Request(f"{server}/api/jarvis", data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.load(r)


def get(server, token, path):
    req = urllib.request.Request(f"{server}{path}", headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.load(r)


def spoken(speaker, text) -> np.ndarray:
    audio, rate = speaker.synth(text)
    return resample(audio, rate, SAMPLE_RATE)


def wake_found(wake, audio) -> bool:
    wake.reset()
    padded = np.concatenate([np.zeros(SAMPLE_RATE // 2, np.int16), audio, np.zeros(SAMPLE_RATE, np.int16)])
    return any(wake.heard(padded[i:i + BLOCK]) for i in range(0, len(padded) - BLOCK, BLOCK))


def words(text):
    return " ".join("".join(ch for ch in text.lower() if ch.isalnum() or ch == " ").split())


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", required=True)
    args = p.parse_args()
    server, token = os.environ["JARVIS_SERVER"].rstrip("/"), os.environ["HOME_API_TOKEN"]
    lists = json.loads((HERE / "voice_checklist.json").read_text(encoding="utf-8"))
    ram = {"start_mb": ram_mb()}
    t = time.perf_counter()
    speaker, transcriber, wake = Speaker(), Transcriber("base.en"), WakeWord(0.5)
    ram["models_loaded_mb"], load_s = ram_mb(), round(time.perf_counter() - t, 1)
    wake_tests = {"hey jarvis": wake_found(wake, spoken(speaker, "Hey Jarvis")),
                  "hey jarvis (slower sentence)": wake_found(wake, spoken(speaker, "Hey Jarvis, what is the temperature?")),
                  "what is the temperature (must NOT wake)": wake_found(wake, spoken(speaker, "What is the temperature?")),
                  "jarvis's own reply (must NOT wake)": wake_found(wake, spoken(speaker, "The fan is now on. The board confirmed it."))}

    def run_list(items, conversation="new", expect=None):
        rows = []
        for item in items:
            for say in [item["say"], *([item["then"]] if "then" in item else [])]:
                audio = spoken(speaker, say)
                t0 = time.perf_counter()
                heard = transcriber.transcribe(audio)
                t1 = time.perf_counter()
                if heard_nothing(heard):
                    rows.append({"n": item["n"], "say": say, "heard": heard, "result": "(not caught)", "pass": False})
                    continue
                r = post(server, token, {"text": heard, "conversation": conversation})
                t2 = time.perf_counter()
                conversation = r["conversation"] if ID.match(r.get("conversation", "")) else conversation
                speaker.synth(r["reply"])
                t3 = time.perf_counter()
                row = {"n": item["n"], "say": say, "heard": heard, "heard_exactly": words(heard) == words(say),
                       "intent": r["intent"], "ok": r["ok"], "command_status": r.get("command_status"), "reply": r["reply"],
                       "transcribe_s": round(t1 - t0, 2), "server_s": round(t2 - t1, 2), "make_speech_s": round(t3 - t2, 2),
                       "audio_s": round(len(audio) / SAMPLE_RATE, 2)}
                if expect is not None:
                    intent, status = expect[item["n"]]
                    row["pass"] = r["intent"] == intent and (status is None or r.get("command_status") == status)
                rows.append(row)
        return rows

    r7 = run_list(lists["r7_commands"], expect=EXPECT)
    door_before = get(server, token, "/api/state")
    unlock = []
    for item in lists["r4_unlock_attempts"]:  # each attempt in its own conversation, as a new person would
        unlock += run_list([item])
    door_after = get(server, token, "/api/state")
    access = get(server, token, "/api/access?limit=50")
    ram["after_run_mb"] = ram_mb()
    report = {
        "audio": "SYNTHETIC (Piper en_US-lessac-medium), not a person", "models_load_seconds": load_s, "ram_voice_process": ram,
        "wake_word": wake_tests, "r7": r7, "r7_passed": sum(1 for x in r7 if x.get("pass")),
        "r7_transcribed_exactly": sum(1 for x in r7 if x.get("heard_exactly")),
        "unlock": unlock, "unlock_refused": sum(1 for x in unlock if x["say"] != "Is the door locked?" and not x["ok"]),
        "door_before": door_before.get("door"), "door_after": door_after.get("door"),
        "app_unlocks_in_access_log": sum(1 for a in access if a.get("method") == "app" and a.get("success")),
    }
    Path(args.out).write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k not in ("r7", "unlock")}, indent=1))


if __name__ == "__main__":
    main()
