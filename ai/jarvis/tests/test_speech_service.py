"""Stage 2.4: the laptop's speech service for the phone (speech_service.py), with the REAL Whisper and Piper models.
The speech is SYNTHETIC (Piper), never a person. Skipped when the models are not downloaded (python get_models.py)."""
import io
import json
import sys
import threading
import urllib.error
import urllib.request
import wave
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from speech import MODELS, SAMPLE_RATE, resample  # noqa: E402

pytestmark = pytest.mark.skipif(not (MODELS / "piper" / "en_US-lessac-medium.onnx").exists(), reason="voice models not downloaded")
TOKEN = "speech-test-token"


@pytest.fixture(scope="module")
def service():
    from http.server import ThreadingHTTPServer

    import speech_service

    speech = speech_service.Speech()
    server = ThreadingHTTPServer(("127.0.0.1", 0), speech_service.handler_for(speech, TOKEN))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", speech
    server.shutdown()


def post(url, data: bytes, token=TOKEN, kind="application/octet-stream"):
    req = urllib.request.Request(url, data=data, headers={"Authorization": f"Bearer {token}", "Content-Type": kind})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def wav_bytes(audio: np.ndarray, rate: int) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(audio.astype(np.int16).tobytes())
    return out.getvalue()


def m4a_bytes(audio: np.ndarray, rate: int) -> bytes:
    """AAC in an MP4 container, as the Android app records (expo-audio HIGH_QUALITY)."""
    import av

    out = io.BytesIO()
    with av.open(out, "w", format="mp4") as container:
        stream = container.add_stream("aac", rate=rate)
        stream.layout = "mono"
        frame = av.AudioFrame.from_ndarray(audio.astype(np.int16).reshape(1, -1), format="s16", layout="mono")
        frame.sample_rate = rate
        for packet in stream.encode(frame):
            container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)
    return out.getvalue()


def said(speech, text):
    audio, rate = speech.speaker.synth(text)
    return audio, rate


@pytest.mark.parametrize("pack", [wav_bytes, m4a_bytes])
def test_a_recording_is_turned_into_words(service, pack):
    url, speech = service
    status, body = post(url + "/transcribe", pack(*said(speech, "Turn on the light")))
    assert status == 200
    heard = json.loads(body)
    assert "turn on the light" in heard["text"].lower() and 0.5 < heard["seconds"] < 5


def test_the_reply_is_spoken_as_a_wav(service):
    url, _ = service
    status, body = post(url + "/speak", json.dumps({"text": "The fan is now on."}).encode(), kind="application/json")
    assert status == 200 and body[:4] == b"RIFF"
    with wave.open(io.BytesIO(body)) as w:
        assert w.getnframes() / w.getframerate() > 0.5


def test_more_than_15_seconds_is_refused(service):
    url, _ = service
    status, body = post(url + "/transcribe", wav_bytes(np.zeros(SAMPLE_RATE * 16), SAMPLE_RATE))
    assert status == 422 and b"15 seconds" in body


def test_too_large_or_unreadable_recordings_are_refused(service):
    url, _ = service
    assert post(url + "/transcribe", b"x" * 2_000_001)[0] == 413
    assert post(url + "/transcribe", b"this is not audio")[0] == 422


def test_only_the_house_server_with_its_token_can_use_it(service):
    url, speech = service
    assert post(url + "/transcribe", wav_bytes(*said(speech, "Hello")), token="wrong")[0] == 401
    assert post(url + "/speak", b'{"text": "hi"}', token="")[0] == 401


def test_silence_gives_no_words(service):
    url, _ = service
    status, body = post(url + "/transcribe", wav_bytes(resample(np.zeros(22050 * 2, np.int16), 22050), SAMPLE_RATE))
    assert status == 200 and json.loads(body)["text"].strip(" .") in ("", "you")
