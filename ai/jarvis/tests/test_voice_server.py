"""Stage 2.3.7: the voice program's own JARVIS conversation (server.py). Only the standard library: no microphone, no
speech models, no house server.  Run:  python -m pytest ai/jarvis/tests/test_voice_server.py"""
import io
import json
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import server  # noqa: E402

ID_A, ID_B = "A" * 21 + "a", "B" * 21 + "b"


class FakeServer:
    """Pretends to be the house server: notes every body it gets, and answers with the next answer."""

    def __init__(self, *answers):
        self.bodies, self.answers = [], list(answers)

    def __call__(self, req, timeout=None):
        self.bodies.append(json.loads(req.data))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(json.dumps(answer).encode())


def test_the_voice_program_keeps_its_own_conversation(monkeypatch):
    fake = FakeServer({"reply": "22", "conversation": ID_A}, {"reply": "24", "conversation": ID_A, "followup": True})
    monkeypatch.setattr(server.urllib.request, "urlopen", fake)
    talk = server.Conversation()
    assert server.ask("http://house", "t", "What was the average temperature yesterday?", talk) == "22"
    assert server.ask("http://house", "t", "and the highest?", talk) == "24"
    assert [b.get("conversation") for b in fake.bodies] == ["new", ID_A]
    assert all(b["spoken"] is True for b in fake.bodies)  # Stage 2.5: the server knows these words were heard, not typed


def test_a_forgotten_conversation_continues_with_the_new_id(monkeypatch):
    fake = FakeServer({"reply": "a", "conversation": ID_A}, {"reply": "b", "conversation": ID_B}, {"reply": "c", "conversation": ID_B})
    monkeypatch.setattr(server.urllib.request, "urlopen", fake)
    talk = server.Conversation()
    for text in ("one", "two", "three"):
        server.ask("http://house", "t", text, talk)
    assert [b["conversation"] for b in fake.bodies] == ["new", ID_A, ID_B]


def test_an_odd_id_from_the_server_is_never_used(monkeypatch):
    fake = FakeServer({"reply": "a", "conversation": "../../x"}, {"reply": "b"})
    monkeypatch.setattr(server.urllib.request, "urlopen", fake)
    talk = server.Conversation()
    server.ask("http://house", "t", "one", talk)
    server.ask("http://house", "t", "two", talk)
    assert [b["conversation"] for b in fake.bodies] == ["new", "new"]


def test_an_older_server_gets_the_old_request(monkeypatch):
    refused = urllib.error.HTTPError("http://house/api/jarvis", 422, "Unprocessable", {}, io.BytesIO(b"{}"))
    fake = FakeServer(refused, {"reply": "fan off"}, {"reply": "light off"})
    monkeypatch.setattr(server.urllib.request, "urlopen", fake)
    talk = server.Conversation()
    assert server.ask("http://house", "t", "Is the fan on?", talk) == "fan off"
    assert server.ask("http://house", "t", "Is the light on?", talk) == "light off"
    assert fake.bodies == [{"text": "Is the fan on?", "conversation": "new", "spoken": True}, {"text": "Is the fan on?"}, {"text": "Is the light on?"}]


def test_the_old_problems_are_still_spoken_the_same_way(monkeypatch):
    def refuse(req, timeout=None):
        raise urllib.error.HTTPError("http://house/api/jarvis", 401, "Unauthorized", {}, io.BytesIO(b"{}"))

    monkeypatch.setattr(server.urllib.request, "urlopen", refuse)
    assert server.ask("http://house", "t", "hi", server.Conversation()) == "The server did not accept the token."

    def away(req, timeout=None):
        raise urllib.error.URLError("down")

    monkeypatch.setattr(server.urllib.request, "urlopen", away)
    assert server.ask("http://house", "t", "hi") == "I could not reach the house server."


def test_without_a_conversation_the_request_is_as_before(monkeypatch):
    fake = FakeServer({"reply": "ok"})
    monkeypatch.setattr(server.urllib.request, "urlopen", fake)
    assert server.ask("http://house", "t", "hello") == "ok"
    assert fake.bodies == [{"text": "hello"}]
