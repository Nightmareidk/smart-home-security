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
    with_memory = conversation is not None and conversation.supported
    try:
        answer = _post(server, token, {"text": text, **({"conversation": conversation.id} if with_memory else {})})
    except urllib.error.HTTPError as e:
        if e.code == 422 and with_memory:
            conversation.supported = False  # a server from before Stage 2.3.7
            return ask(server, token, text, conversation)
        return "The server did not accept the token." if e.code == 401 else f"The house server had a problem ({e.code})."
    except (urllib.error.URLError, TimeoutError):
        return "I could not reach the house server."
    if with_memory and isinstance(answer.get("conversation"), str) and ID.match(answer["conversation"]):
        conversation.id = answer["conversation"]
    return answer["reply"]


def _post(server: str, token: str, body: dict) -> dict:
    req = urllib.request.Request(
        f"{server.rstrip('/')}/api/jarvis",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=8) as res:
        return json.load(res)
