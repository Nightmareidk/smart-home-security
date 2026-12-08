"""Speech for the PHONE (Stage 2.4): Whisper (speech to text) and Piper (text to speech) as a small service on this laptop.

    .venv\\Scripts\\python.exe speech_service.py            then start the house server; the app's microphone button works

The house server (POST /api/jarvis/voice) sends it the phone's recording and gets the words back, answers with the same
JARVIS as for typed questions, and asks it for the spoken reply. The models are loaded ONCE, when this starts.

- Only on 127.0.0.1: the phone never talks to it, only the house server on the same laptop does. Every request needs
  the house server's API token (HOME_API_TOKEN, the same one), so no other program can use it.
- Nothing is kept: the recording is decoded in memory and forgotten. No audio or text is written to disk or a log.
- At most MAX_BYTES of audio and MAX_SECONDS of speech; one request at a time (the laptop has little RAM).

The laptop's own "Hey Jarvis" program (voice.py) is separate and unchanged; both can run at the same time.
"""
import hmac
import io
import json
import logging
import os
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

from speech import SAMPLE_RATE, Speaker, Transcriber

log = logging.getLogger("jarvis.speech")
MAX_BYTES = 2_000_000  # about 2 minutes of phone audio (AAC): far more than MAX_SECONDS
MAX_SECONDS = 15.0
MAX_TEXT = 600


def decode(data: bytes) -> np.ndarray:
    """Any recording PyAV can read (m4a/AAC from Android, webm/Opus from a browser, wav) -> 16 kHz mono int16, in memory.
    Stops reading after MAX_SECONDS (plus a little), so a long recording is refused without decoding all of it."""
    import av

    resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
    parts, total = [], 0
    with av.open(io.BytesIO(data), mode="r") as container:
        for frame in container.decode(audio=0):
            for out in resampler.resample(frame):
                chunk = out.to_ndarray().reshape(-1)
                parts.append(chunk)
                total += len(chunk)
            if total > (MAX_SECONDS + 1) * SAMPLE_RATE:
                break
        for out in resampler.resample(None):
            parts.append(out.to_ndarray().reshape(-1))
    return np.concatenate(parts).astype(np.int16) if parts else np.zeros(0, np.int16)


class Speech:
    def __init__(self, whisper: str = "base.en"):
        self.transcriber, self.speaker = Transcriber(whisper), Speaker()
        self.lock = threading.Lock()  # one at a time: the models are shared

    def transcribe(self, data: bytes) -> dict:
        audio = decode(data)
        seconds = len(audio) / SAMPLE_RATE
        if seconds > MAX_SECONDS:
            raise ValueError(f"The recording is longer than {MAX_SECONDS:.0f} seconds.")
        with self.lock:
            text = self.transcriber.transcribe(audio)
        return {"text": text, "seconds": round(seconds, 2)}

    def speak(self, text: str) -> bytes:
        with self.lock:
            audio, rate = self.speaker.synth(text[:MAX_TEXT])
        out = io.BytesIO()
        with wave.open(out, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(audio.tobytes())
        return out.getvalue()


def handler_for(speech: Speech, token: str):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # never log what was said
            pass

        def _send(self, status: int, body: bytes, kind: str = "application/json"):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data: dict):
            self._send(status, json.dumps(data).encode())

        def _allowed(self) -> bool:
            given = self.headers.get("Authorization", "").removeprefix("Bearer ")
            return bool(token) and hmac.compare_digest(given.encode(), token.encode())

        def do_GET(self):
            if self.path == "/health":
                return self._json(200, {"ok": True})
            self._json(404, {"detail": "not found"})

        def do_POST(self):
            if not self._allowed():
                return self._json(401, {"detail": "not authorised"})
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > MAX_BYTES:
                left = min(length, 8 * MAX_BYTES)  # read (and forget) what was sent, so the sender gets the answer
                while left > 0:
                    left -= len(self.rfile.read(min(left, 65536)) or b"x" * left)
                return self._json(413, {"detail": "The recording is empty or too large."})
            data = self.rfile.read(length)
            try:
                if self.path == "/transcribe":
                    return self._json(200, speech.transcribe(data))
                if self.path == "/speak":
                    text = json.loads(data).get("text", "")
                    if not isinstance(text, str) or not text.strip():
                        return self._json(422, {"detail": "no text"})
                    return self._send(200, speech.speak(text), "audio/wav")
            except ValueError as e:
                return self._json(422, {"detail": str(e)})
            except Exception as e:  # an audio format that cannot be decoded, and the like
                log.warning("Speech request failed (%s).", type(e).__name__)
                return self._json(422, {"detail": "The recording could not be read."})
            self._json(404, {"detail": "not found"})

    return Handler


def main():
    import argparse

    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--whisper", default="base.en")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    token = os.environ.get("HOME_API_TOKEN", "")
    if not token:
        raise SystemExit("Set HOME_API_TOKEN (the house server's token) first.")
    speech = Speech(args.whisper)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), handler_for(speech, token))
    print(f"Phone speech ready on 127.0.0.1:{args.port} (Whisper {args.whisper}, Piper). Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
