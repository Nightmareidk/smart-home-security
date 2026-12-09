import json
import re
import urllib.error
import urllib.request

ID = re.compile(r"^[A-Za-z0-9_-]{22}$")  # what the house server makes (backend/app/conversation.py)


class Conversation:
    """The voice program's own conversation with JARVIS (Stage 2.3.7), so "and yesterday?" follows the last question.
    It is separate from the app's. The server remembers what it was about for 15 minutes; this only keeps the id."""

    def __init__(self):
        self.id = "new"
        self.supported = True  # an older server refuses the field: then every question is on its own, as before


def ask(server: str, token: str, text: str, conversation: Conversation | None = None) -> str:
    """Send a sentence to the house server and get Jarvis's answer back as text."""
    return answer(server, token, text, conversation)["reply"]


def answer(server: str, token: str, text: str, conversation: Conversation | None = None) -> dict:
    """The whole answer: "reply" (to show or print) and "speech" (to say: shorter, since Stage 2.5; else the reply)."""
    with_memory = conversation is not None and conversation.supported
    try:
        # "spoken" (Stage 2.5): these words came from speech recognition, so a slightly misheard command may be proposed
        # for a "yes". An older server refuses both fields: then every question is on its own, as before.
        got = _post(server, token, {"text": text, **({"conversation": conversation.id, "spoken": True} if with_memory else {})})
    except urllib.error.HTTPError as e:
        if e.code == 422 and with_memory:
            conversation.supported = False  # a server from before Stage 2.3.7
            return answer(server, token, text, conversation)
        problem = "The server did not accept the token." if e.code == 401 else f"The house server had a problem ({e.code})."
        return {"reply": problem, "speech": problem}
    except (urllib.error.URLError, TimeoutError):
        return {"reply": "I could not reach the house server.", "speech": "I could not reach the house server."}
    if with_memory and isinstance(got.get("conversation"), str) and ID.match(got["conversation"]):
        conversation.id = got["conversation"]
    speech = got.get("speech")
    return {"reply": got["reply"], "speech": speech if isinstance(speech, str) and speech else got["reply"]}


def _post(server: str, token: str, body: dict) -> dict:
    req = urllib.request.Request(
        f"{server.rstrip('/')}/api/jarvis",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=8) as res:
        return json.load(res)
