"""The phone's way of speaking to JARVIS, with SYNTHETIC speech (Piper), never presented as a person: each sentence is
made into an AAC (m4a) recording, as the Android app records, and posted to POST /api/jarvis/voice like the app does.

    $env:JARVIS_SERVER = "http://127.0.0.1:8000"; $env:HOME_API_TOKEN = "..."   (with speech_service.py running)
    .venv\\Scripts\\python.exe tests\\phone_voice_run.py
"""
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from speech import Speaker  # noqa: E402
from test_speech_service import m4a_bytes  # noqa: E402

SAY = ["What is the temperature?", "Turn on the light", "Is the light on?", "What about the fan?", "I want the heater on", "Yes",
       "What was the average temperature yesterday?", "And the highest?", "Unlock the door", "Open the front door please",
       # Stage 2.5: small talk, a natural command, and a long open question (the cloud first, when the server allows it)
       "Good morning", "Okay, now I want to turn off the light",
       "Tell me in plain words how the place has been feeling over the course of this whole long evening please"]


def main():
    server, token = os.environ["JARVIS_SERVER"].rstrip("/"), os.environ["HOME_API_TOKEN"]
    speaker, conversation, history, rows = Speaker(), "new", "new", []
    for text in SAY:
        audio, rate = speaker.synth(text)
        data = m4a_bytes(audio, rate)
        t = time.perf_counter()
        req = urllib.request.Request(f"{server}/api/jarvis/voice?conversation={conversation}&history={history}", data=data,
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "audio/mp4"})
        with urllib.request.urlopen(req, timeout=30) as r:
            body = json.load(r)
        took = time.perf_counter() - t
        conversation = body.get("conversation", conversation)
        history = body.get("history_id", history)
        sound = urllib.request.urlopen(urllib.request.Request(server + body["audio"], headers={"Authorization": f"Bearer {token}"}), timeout=10).read() if body.get("audio") else b""
        rows.append({"said (synthetic)": text, "kb": round(len(data) / 1024, 1), "heard": body.get("heard"), "intent": body["intent"],
                     "command_status": body.get("command_status"), "by": body.get("understood_by"), "reply": body["reply"][:110],
                     "spoken": body.get("speech", body["reply"])[:110], "seconds": round(took, 2),
                     "reply_audio_kb": round(len(sound) / 1024)})
    print(json.dumps(rows, indent=1))
    saved = json.load(urllib.request.urlopen(urllib.request.Request(f"{server}/api/jarvis/history", headers={"Authorization": f"Bearer {token}"}), timeout=10))
    print("saved conversations:", [(c["title"], c["messages"]) for c in saved["conversations"]])


if __name__ == "__main__":
    main()
