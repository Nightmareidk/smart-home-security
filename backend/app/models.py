from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

# Stage 2.3.7: a JARVIS conversation is "new", or an id that the server made (conversation.py, secrets.token_urlsafe(16)).
CONVERSATION_ID_OR_NEW = r"^(?:new|[A-Za-z0-9_-]{22})$"
ACTUATORS = ("light", "growlight", "pump", "fan", "humidifier", "heater", "buzzer")
ActuatorName = Literal["light", "growlight", "pump", "fan", "humidifier", "heater", "buzzer"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ActuatorCommand(Strict):
    action: Literal["on", "off", "toggle"]
    seconds: float | None = Field(default=None, gt=0, le=600)


class DoorCommand(Strict):
    action: Literal["lock", "unlock"]
    # For unlock: how long the door stays open before the board locks it again.
    seconds: float | None = Field(default=None, gt=0, le=30)
    # Who is asking. Voice and face may never unlock the door (see hub.py); they may still lock it.
    source: Literal["app", "voice", "auto", "face"] = "app"
    # Still accepted from older clients, but not used: the access log has what the door board reports (see hub.py).
    user: str | None = Field(default=None, min_length=1, max_length=40)


class ArmedCommand(Strict):
    armed: bool


class SilenceCommand(Strict):
    # The person has to confirm it in the app. There is no way to skip the safety rules (see alarm.py).
    confirm: StrictBool

    @field_validator("confirm")
    @classmethod
    def _must_be_confirmed(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Silencing the alarm must be confirmed.")
        return value


class JarvisRequest(Strict):
    text: str = Field(min_length=1, max_length=200)
    # Stage 2.3.7: "new", or the id the server sent back. Left out: no memory, as before (docs/JARVIS_MEMORY.md).
    conversation: str | None = Field(default=None, pattern=CONVERSATION_ID_OR_NEW)
    # Stage 2.5: the saved conversation to add this to ("new", or the id the server sent back). Left out: not saved.
    history: str | None = Field(default=None, pattern=CONVERSATION_ID_OR_NEW)
    # Stage 2.5 fix: the words came from speech recognition (the laptop's voice program). Only then can a slightly
    # misheard command be proposed for a "yes"; typed words are never corrected.
    spoken: StrictBool = False


class HistorySettings(Strict):
    """Stage 2.5: whether JARVIS saves conversations, and for how many days without a new message."""

    enabled: StrictBool
    retention_days: int = Field(ge=1, le=365)


class ConversationTitle(Strict):
    title: str = Field(min_length=1, max_length=80)


class JarvisModeRequest(Strict):
    """Only the mode. Permission for the cloud, a key or any other setting can never be sent from the app."""

    mode: Literal["local", "cloud", "auto", "rules", "smart"]


class LabResult(Strict):
    result: Literal["detected", "not_detected", "inconclusive"]
    target: str = Field(min_length=1, max_length=80)
    notes: str = Field(default="", max_length=1000)
    author: str = Field(default="", max_length=80)
