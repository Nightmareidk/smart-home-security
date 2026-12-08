"""JARVIS's short conversation memory (Stage 2.3.7, docs/JARVIS_MEMORY.md).

Each conversation remembers only fixed, already checked values about its LAST question, never words:

    read          the part of the house that was read now (an llm.CLARIFY_OPTIONS name, or "people")
    history       the HistoryRequest that was answered from the saved history (fixed values, checked again on use)
    options       a question back that is still open: two CLARIFY_OPTIONS names, or ("device",)
    period_for    "which period?" is still open for this HistoryRequest (its period is "unspecified")

No transcript, no answer, no number from the house and nothing a model wrote is kept, so a follow-up always reads the
house again. Everything is in memory only: nothing is saved to the database, and a restart forgets every conversation.

A conversation is forgotten after IDLE_SECONDS without a question. At most MAX_CONVERSATIONS are kept: a new one then
pushes out the one that was used longest ago. The server makes every conversation id (secrets.token_urlsafe), so an app
cannot choose one; an unknown or forgotten id simply gets a new, empty conversation.

There are no user accounts: everyone with the API token can use the server, and so could use a conversation whose id they
know. Ids are random (128 bits) and only sent to the app that started the conversation. A conversation only holds what
the last question was about, which anyone with the token can read from the house anyway.
"""
import re
import secrets
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

from .history import HistoryRequest
from .llm import CLARIFY_OPTIONS
from .models import ACTUATORS, CONVERSATION_ID_OR_NEW

PROPOSABLE = ("actuator", "water", "door_lock")  # never unlocking, disarming or silencing (jarvis.PROPOSABLE)

ID_OR_NEW = re.compile(CONVERSATION_ID_OR_NEW)  # what the API accepts (models.JarvisRequest)

IDLE_SECONDS = 15 * 60
MAX_CONVERSATIONS = 200
NEW = "new"  # what an app sends to start a conversation
ID = re.compile(r"^[A-Za-z0-9_-]{22}$")  # secrets.token_urlsafe(16)
READS = (*CLARIFY_OPTIONS, "people")


@dataclass(frozen=True)
class Context:
    """What the last question was about. Only fixed values, each checked here."""

    read: str | None = None
    history: HistoryRequest | None = None
    options: tuple[str, ...] | None = None
    period_for: HistoryRequest | None = None
    # Stage 2.3.8: a command JARVIS asked to confirm ("Do you want me to turn on the fan? Say yes"): (kind, device, on),
    # and when it was asked. Only the next message of this conversation can confirm it, once, within 30 seconds.
    proposal: tuple | None = None
    proposed_at: float = 0.0

    def __post_init__(self):
        if self.read is not None and self.read not in READS:
            raise ValueError("not a part of the house")
        if self.history is not None and not isinstance(self.history, HistoryRequest):
            raise ValueError("not a checked history request")
        if self.period_for is not None and (not isinstance(self.period_for, HistoryRequest) or self.period_for.period != "unspecified"):
            raise ValueError("not a request that waits for its period")
        if self.proposal is not None and not (
                len(self.proposal) == 3 and self.proposal[0] in PROPOSABLE
                and (self.proposal[1] is None or self.proposal[1] in ACTUATORS) and self.proposal[2] in (True, False, None)):
            raise ValueError("not a command that can be proposed")
        if self.options is not None and self.options != ("device",) and not (
                len(self.options) == 2 and all(o in CLARIFY_OPTIONS for o in self.options)):
            raise ValueError("not a question back")

    @property
    def empty(self) -> bool:
        return self == EMPTY


EMPTY = Context()


class Memory:
    """One conversation. Questions in it may overlap (two taps, or a slow model): each one notes its turn when it starts,
    and only the newest question may change what is remembered, so an older, slower one can never overwrite it."""

    def __init__(self, conversation_id: str, now: float, renewed: bool = False, clock: Callable[[], float] = time.monotonic):
        self.id = conversation_id
        self.clock = clock
        self.used = now
        self.renewed = renewed  # the app sent an id this server does not know (forgotten, restarted, or another server)
        self.context = EMPTY
        self._turns = 0

    def begin(self) -> tuple[int, Context]:
        self._turns += 1
        return self._turns, self.context

    def keep(self, turn: int, context: Context) -> bool:
        if turn != self._turns:
            return False  # a newer question started meanwhile: its context wins
        self.context = context
        return True


class Conversations:
    def __init__(self, idle_seconds: float = IDLE_SECONDS, capacity: int = MAX_CONVERSATIONS,
                 clock: Callable[[], float] = time.monotonic):
        self.idle, self.capacity, self.clock = idle_seconds, capacity, clock
        self._all: OrderedDict[str, Memory] = OrderedDict()  # the one used longest ago first

    def open(self, wanted: str) -> Memory:
        """The conversation with this id, or a new one ("new", or an id that is unknown or was forgotten)."""
        now = self.clock()
        self._forget_idle(now)
        memory = self._all.get(wanted) if wanted != NEW and ID.match(wanted or "") else None
        if memory is None:
            memory = Memory(self._new_id(), now, renewed=wanted != NEW, clock=self.clock)
            self._all[memory.id] = memory
            while len(self._all) > self.capacity:
                self._all.popitem(last=False)
        else:
            self._all.move_to_end(memory.id)
            memory.used = now
            memory.renewed = False
        return memory

    def forget(self, conversation_id: str) -> None:
        self._all.pop(conversation_id, None)

    def __len__(self) -> int:
        return len(self._all)

    def _forget_idle(self, now: float) -> None:
        while self._all:
            oldest = next(iter(self._all.values()))
            if now - oldest.used < self.idle:
                break
            self._all.popitem(last=False)

    def _new_id(self) -> str:
        while True:
            new = secrets.token_urlsafe(16)
            if new not in self._all and ID.match(new):
                return new
