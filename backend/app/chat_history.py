"""JARVIS's saved conversations (Stage 2.5): the messages, in the existing SQLite database (tables chat_conversations and
chat_messages, db.py).

- Saved only while history is on (Settings: on by default), and deleted after RETENTION days without a new message
  (30 by default, 1 to 365). Each conversation, or all of them, can be deleted at once.
- Text only: the user's words (typed, or what the laptop heard from a recording), JARVIS's reply, and a few labels.
  Never audio, never a key, token or password (a message JARVIS refused as a secret is not saved), never face or
  fingerprint data (JARVIS never has any).
- Separate from the short conversation memory (conversation.py): reopening an old conversation shows its messages, but
  JARVIS starts a NEW memory. Nothing from an old conversation is ever carried out again, a question back or "yes" is
  never restored, and old readings are only shown as what was said then.
- There are no user accounts: everyone with the API token can see and delete the saved conversations. This is a shared
  household history, not a private one.
"""
import json
import re
import secrets
import time

from .db import Database

ENABLED_KEY = "jarvis.history.enabled"
RETENTION_KEY = "jarvis.history.retention_days"
DEFAULT_RETENTION_DAYS = 30
MAX_RETENTION_DAYS = 365
MAX_CONVERSATIONS_LISTED = 100
MAX_MESSAGES = 500
TITLE_LENGTH = 60
NEW_TITLE = "New conversation"
ID = re.compile(r"^[A-Za-z0-9_-]{22}$")
# A reply that refused a secret: the user's words are not saved (they may contain one).
SECRET_REPLIES = ("I cannot share passwords, keys, tokens or settings.",)
NOT_SAVED = "(not saved: it looked like a password, key or other secret)"
# What JARVIS understood as small talk, help, "nothing heard", a "yes"/"no" or "ask again" never names a conversation:
# the first real question or command does (fix after Android testing, where "how are you" became a title).
NO_TITLE_INTENTS = frozenset({"chat", "help", "empty", "not_heard", "propose", "context_missing"})
# Words that make a poor title on their own.
NOT_A_TITLE = re.compile(r"^(?:hi|hello|hey|thanks|thank you|ok|okay|yes|no|good (?:morning|afternoon|evening|night)|bye|goodbye)\b", re.I)


def settings(db: Database) -> dict:
    enabled = db.get_setting(ENABLED_KEY, "1") == "1"
    try:
        days = int(db.get_setting(RETENTION_KEY, str(DEFAULT_RETENTION_DAYS)))
    except ValueError:
        days = DEFAULT_RETENTION_DAYS
    return {"enabled": enabled, "retention_days": min(max(days, 1), MAX_RETENTION_DAYS)}


def save_settings(db: Database, enabled: bool, retention_days: int) -> dict:
    db.set_settings({ENABLED_KEY: "1" if enabled else "0", RETENTION_KEY: str(retention_days)})
    forget_old(db)
    return settings(db)


def forget_old(db: Database, now: float | None = None) -> int:
    days = settings(db)["retention_days"]
    return db.chat_delete(older_than=(now or time.time()) - days * 86400)


def title_from(text: str) -> str | None:
    """A short title from the first meaningful words, or None (a greeting, "thanks", "yes")."""
    words = " ".join(text.split()).strip(" .!?,")
    words = re.sub(r"^(?:hey |ok |okay )?jarvis[,.!]? ", "", words, flags=re.I)
    if len(words) < 3 or NOT_A_TITLE.match(words) and len(words.split()) <= 3:
        return None
    title = words[0].upper() + words[1:]
    return title if len(title) <= TITLE_LENGTH else title[: TITLE_LENGTH - 1].rstrip() + "…"


def record(db: Database, history_id: str | None, user_text: str, reply: dict, spoken: bool, now: float | None = None) -> str | None:
    """Saves one question and its answer. Returns the conversation's id (a new one for "new", a missing or unknown id),
    or None when history is off."""
    if not settings(db)["enabled"]:
        return None
    now = now or time.time()
    forget_old(db, now)
    conversation = db.chat_get(history_id) if history_id and ID.match(history_id) else None
    if conversation is None:
        history_id = secrets.token_urlsafe(16)
        db.chat_create(history_id, NEW_TITLE, now)
        conversation = {"title": NEW_TITLE, "named": 0}
    words = NOT_SAVED if reply.get("reply", "").startswith(SECRET_REPLIES) else user_text
    meta = {k: reply[k] for k in ("intent", "understood_by", "command_status") if reply.get(k)}
    db.chat_add(history_id, now, "user", words, spoken, "{}")
    db.chat_add(history_id, now, "jarvis", reply.get("reply", ""), False, json.dumps(meta))
    titled = reply.get("intent") not in NO_TITLE_INTENTS  # small talk ("Hey Jarvis, how are you?") is never the title
    if titled and not conversation["named"] and conversation["title"] == NEW_TITLE and words != NOT_SAVED:
        title = title_from(words)
        if title:
            db.chat_set_title(history_id, title, named=False)
    return history_id


def conversation(db: Database, history_id: str) -> dict | None:
    found = db.chat_get(history_id) if ID.match(history_id or "") else None
    if found is None:
        return None
    messages = [{"role": m["role"], "text": m["text"], "ts": m["ts"], "spoken": bool(m["spoken"]), **json.loads(m["meta"] or "{}")}
                for m in db.chat_messages(history_id, MAX_MESSAGES)]
    return {"id": found["id"], "title": found["title"], "created": found["created"], "updated": found["updated"], "messages": messages}
