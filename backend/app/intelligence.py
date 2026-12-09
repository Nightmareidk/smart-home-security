"""JARVIS's intelligence modes: which language model, if any, may choose the read-only tool for a question that the
rules did not understand (docs/JARVIS_LLM.md).

    local  Ollama on this laptop. Never the cloud.
    cloud  Groq. Only with HOME_LLM_CLOUD_ALLOWED=true and a key. Never Ollama.
    auto   The local AI first. The cloud only when the local AI could not answer for a technical reason, cloud
           processing AND automatic cloud fallback are allowed in the settings, and enough time is left. One hop at most.
    rules  No language model at all.
    smart  Stage 2.5, the default: JARVIS chooses per question (route()). The local AI first; the cloud first only for a
           complex question (long, or asking to explain or compare) when cloud processing is allowed and the cloud is
           not rate-limited. If the first one fails for a technical reason, the other one is asked once (the cloud only
           when allowed), within the same time budget. Never both for one answer. Both down: the rules answer.

Both providers are made once and kept, so their limits, counts and waits stay the same when the mode changes. Nothing
here makes a request by itself, except loading the local model in local or automatic mode. Safety stays in jarvis.py:
the rules run first, commands never reach a model, and every answer is written from the house by the same code.
"""
import asyncio
import logging
import re
import time
from collections import deque
from dataclasses import dataclass
from typing import Literal, get_args

from .config import Settings
from .llm import Choice, GroqProvider, LlmError, OllamaProvider, Provider

log = logging.getLogger("home.intelligence")

Mode = Literal["local", "cloud", "auto", "rules", "smart"]
MODES: tuple[str, ...] = get_args(Mode)
MODE_KEY = "jarvis.mode"  # in the settings table

# Local problems after which automatic mode may ask the cloud. Not "busy": the local AI is answering someone else, and
# its one-at-a-time limit must not be got round. A valid "action" or "unsupported" answer is not a problem at all.
FALLBACK_REASONS = frozenset({"starting", "timeout", "unreachable", "model_missing", "http_error", "invalid_output", "error"})
# The local AI is known to be down: automatic mode does not wait for it, but checks it again in the background.
KNOWN_DOWN = frozenset({"unreachable", "model_missing", "http_error"})
GRACE = 0.5  # seconds for a provider to stop by itself before it is stopped from outside
# Stage 2.5: the cloud's own problems, after which smart mode asks the local AI instead (and the cloud is not tried first
# again while it reports one of the first two).
CLOUD_DOWN = frozenset({"rate_limited", "not_authorized"})
SMART_FALLBACK = FALLBACK_REASONS | CLOUD_DOWN | {"cloud_not_allowed", "no_key"}
COMPLEX_WORDS = 16  # a question this long goes to the cloud first (when allowed)
REASONING = re.compile(
    r"\b(?:why|explain|explanation|compare|comparison|difference|differ|versus|vs|trend|pattern|reason|recommend|"
    r"advise|suggest|analy[sz]e|summari[sz]e|what does .+ mean|how come)\b"
)


def route(question: str) -> str:
    """Smart mode: "cloud" for a complex question, "local" otherwise. Simple, explainable and conservative: most questions
    the rules do not understand are short, and stay on this laptop."""
    words = len(question.split())
    if words >= COMPLEX_WORDS or (words >= 8 and REASONING.search(question.lower())):
        return "cloud"
    return "local"


@dataclass(frozen=True)
class Outcome:
    """What happened to one question.

    location: the model that chose (choice), or whose problem is reported (reason). fallback: in automatic mode, why the
    local AI did not answer before the cloud was asked. both: neither of them could answer.
    """

    location: Literal["local", "cloud"]
    choice: Choice | None = None
    reason: str | None = None
    fallback: str | None = None
    both: bool = False
    fallback_from: str = "local"  # Stage 2.5: smart mode can also fall back from the cloud to the local AI


class ModeRefused(Exception):
    """The mode cannot be chosen now. reason: llm_disabled, cloud_not_allowed, no_key or too_many_changes."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class ModeNotSaved(Exception):
    """The database did not save the mode, so it was not changed."""


class Intelligence:
    """Both providers, the selected mode, and the way between them. Made only when HOME_LLM_ENABLED is true."""

    LOCAL_RECHECK_SECONDS = 15.0  # a local AI that is down is checked again at most this often

    def __init__(self, settings: Settings, local: Provider | None = None, cloud: Provider | None = None, clock=time.monotonic):
        self._settings, self._clock = settings, clock
        self.local: Provider = local if local is not None else OllamaProvider(settings)
        self.cloud: Provider = cloud if cloud is not None else GroqProvider(settings)
        self._selected: str = settings.configured_mode()
        self._stored: str | None = None
        self._notice: str | None = None
        self._changes: deque[float] = deque()
        self._local_woken = float("-inf")

    # ---------------------------------------------------------------- the mode
    def restore(self, db) -> None:
        """At start-up: the mode chosen in the app, if it is still allowed. Never a mode the settings do not allow."""
        try:
            raw = db.get_setting(MODE_KEY)
        except Exception as e:  # an old or broken database: the settings decide
            log.warning("The saved JARVIS mode could not be read (%s), so the settings decide.", type(e).__name__)
            return
        if raw is None:
            return
        if raw not in MODES:
            self._notice = "stored_invalid"
            log.warning("The saved JARVIS mode is not a known mode, so the settings decide (%s).", self._selected)
            return
        self._stored = raw
        why = self.refusal(raw)
        if why:
            self._notice = "stored_not_allowed"
            log.warning("The saved JARVIS mode %s is not allowed now (%s), so the settings decide (%s).", raw, why, self._selected)
            return
        self._selected = raw

    def refusal(self, mode: str) -> str | None:
        """Why this mode cannot be chosen now, or None. Only the server's settings decide this, never the app."""
        s = self._settings
        if mode == "rules":
            return None
        if not s.llm_enabled:
            return "llm_disabled"
        if mode == "cloud":
            return self._cloud_refusal()
        return None

    def fallback_refusal(self) -> str | None:
        """Why automatic mode cannot use the cloud, or None."""
        return self._cloud_refusal() or (None if self._settings.llm_auto_cloud_fallback_allowed else "fallback_not_allowed")

    def _cloud_refusal(self) -> str | None:
        s = self._settings
        if not (s.llm_enabled and s.llm_cloud_allowed):
            return "cloud_not_allowed"
        return "no_key" if s.llm_cloud_api_key is None else None

    @property
    def selected(self) -> str:
        return self._selected

    @property
    def effective(self) -> str:
        """What new questions get. Cloud mode without permission or a key is really the rules: nothing is sent."""
        return "rules" if self._selected == "cloud" and self._cloud_refusal() else self._selected

    @property
    def uses_model(self) -> bool:
        return self._selected != "rules"

    def set_mode(self, mode: str, db) -> None:
        """Saves the mode, then uses it for new questions. Questions already being answered finish as they started."""
        now = self._clock()
        while self._changes and now - self._changes[0] >= 60:
            self._changes.popleft()
        if len(self._changes) >= self._settings.llm_mode_changes_per_minute:
            raise ModeRefused("too_many_changes")
        self._changes.append(now)
        why = self.refusal(mode)
        if why:
            raise ModeRefused(why)
        try:
            db.set_setting(MODE_KEY, mode)
        except Exception as e:
            log.warning("The JARVIS mode could not be saved (%s), so it was not changed.", type(e).__name__)
            raise ModeNotSaved() from None
        self._selected, self._stored, self._notice = mode, mode, None
        log.info("JARVIS mode changed to %s.", mode)
        self.start_loading()

    # ---------------------------------------------------------------- providers
    def start_loading(self) -> None:
        """Loads the local model in the background in local and automatic mode. Nothing for the cloud or the rules."""
        if self._selected in ("local", "auto", "smart"):
            self._wake_local()

    def _wake_local(self) -> None:
        state = self.local.status()["state"]
        if state in ("starting", "ready"):
            return
        now = self._clock()
        if state == "unavailable" and now - self._local_woken < self.LOCAL_RECHECK_SECONDS:
            return  # it was checked a moment ago: quick mode changes or questions must not start load after load
        self._local_woken = now
        self.local.start_loading()

    def status(self) -> dict | None:
        """The provider that new questions go to first, as the app has always been told. None for the rules."""
        if self._selected == "rules":
            return None
        return (self.cloud if self._selected == "cloud" else self.local).status()

    @property
    def name(self) -> str:
        return {"local": self.local.name, "auto": self.local.name, "smart": self.local.name, "cloud": self.cloud.name}.get(self._selected, "rules")

    @property
    def location(self) -> str:
        return "cloud" if self._selected == "cloud" else "local"

    async def close(self) -> None:
        for provider in (self.local, self.cloud):
            try:
                await provider.close()
            except Exception as e:  # one must not stop the other from closing
                log.warning("A language model provider did not close cleanly (%s).", type(e).__name__)

    # ---------------------------------------------------------------- questions
    async def ask(self, question: str, spent: float = 0.0) -> Outcome | None:
        """Which tool the selected mode's model chose for this question. None in rules mode.

        spent: seconds since the request arrived. All model work for it ends within the budget from then.
        """
        s = self._settings
        deadline = self._clock() - max(spent, 0.0) + s.llm_request_budget_seconds
        mode = self._selected  # a snapshot for the first model only; a fallback checks the mode again
        if mode == "rules":
            return None
        if mode == "local":
            return await self._ask_one(self.local, "local", question, deadline - self._clock())
        if mode == "cloud":
            why = self._may_ask_cloud(fallback=False)
            if why:
                return Outcome("cloud", reason=why)
            return await self._ask_one(self.cloud, "cloud", question, deadline - self._clock())
        if mode == "smart":
            return await self._ask_smart(question, deadline)
        return await self._ask_automatic(question, deadline)

    async def _ask_smart(self, question: str, deadline: float) -> Outcome:
        s = self._settings
        cloud_status = self.cloud.status()
        cloud_ok = self._cloud_refusal() is None and not (cloud_status["state"] == "unavailable" and cloud_status["problem"] in CLOUD_DOWN)
        local_status = self.local.status()
        local_down = local_status["state"] == "unavailable" and local_status["problem"] in KNOWN_DOWN
        if local_down:
            self._wake_local()  # do not wait for it now, but let it come back
        order = ("cloud", "local") if (route(question) == "cloud" and cloud_ok) or (local_down and cloud_ok) else ("local", "cloud")
        providers = {"local": self.local, "cloud": self.cloud}
        # With somewhere to fall back to, the first one gets a share of the time; otherwise all of it.
        other_possible = (cloud_ok if order[1] == "cloud" else not local_down)
        share = s.llm_auto_local_seconds if other_possible else float("inf")
        if order[0] == "local" and local_down:
            first = Outcome("local", reason=local_status["problem"])
        else:
            first = await self._ask_one(providers[order[0]], order[0], question, min(share, deadline - self._clock()))
        if first.choice is not None or first.reason not in SMART_FALLBACK:
            return first  # an answer, a valid refusal, or busy
        second = order[1]
        # Checked again now: the settings or the mode may have changed meanwhile. The cloud only when allowed.
        if self._selected != "smart" or (second == "cloud" and self._cloud_refusal() is not None) or (second == "local" and local_down):
            return first
        left = deadline - self._clock()
        if left < s.llm_auto_min_cloud_seconds:
            return first  # not enough time for a fair try
        other = await self._ask_one(providers[second], second, question, left)
        if other.choice is not None:
            return Outcome(second, choice=other.choice, fallback=first.reason, fallback_from=first.location)
        return Outcome(second, reason=other.reason, fallback=first.reason, both=True, fallback_from=first.location)

    async def _ask_automatic(self, question: str, deadline: float) -> Outcome:
        s = self._settings
        status = self.local.status()
        if status["state"] == "unavailable" and status["problem"] in KNOWN_DOWN:
            self._wake_local()  # do not wait for it now, but let it come back
            first = Outcome("local", reason=status["problem"])
        else:
            first = await self._ask_one(self.local, "local", question, min(s.llm_auto_local_seconds, deadline - self._clock()))
        if first.choice is not None or first.reason not in FALLBACK_REASONS:
            return first  # an answer, a valid refusal, or busy
        # Checked again now, not when the question arrived: the mode or the settings may have changed meanwhile.
        if self._may_ask_cloud(fallback=True):
            return first
        left = deadline - self._clock()
        if left < s.llm_auto_min_cloud_seconds:
            return first  # not enough time for a fair try: better a clear answer now than a late one
        second = await self._ask_one(self.cloud, "cloud", question, left)
        if second.choice is not None:
            return Outcome("cloud", choice=second.choice, fallback=first.reason)
        return Outcome("cloud", reason=second.reason, fallback=first.reason, both=True)

    def _may_ask_cloud(self, fallback: bool) -> str | None:
        """Checked right before every cloud request, including a fallback. None means it may be sent."""
        why = self.fallback_refusal() if fallback else self._cloud_refusal()
        if why:
            return why
        return None if self._selected == ("auto" if fallback else "cloud") else "mode_changed"

    async def _ask_one(self, provider: Provider, location: str, question: str, seconds: float) -> Outcome:
        if seconds <= 0:
            return Outcome(location, reason="timeout")
        try:
            # The provider stops itself after `seconds`. The outer limit only catches one that does not.
            choice = await asyncio.wait_for(provider.choose(question, timeout=seconds), seconds + GRACE)
        except LlmError as e:
            return Outcome(location, reason=e.reason)
        except TimeoutError:
            return Outcome(location, reason="timeout")
        except Exception:  # a broken provider must never break JARVIS
            log.exception("The %s language model failed", location)
            return Outcome(location, reason="error")
        return Outcome(location, choice=choice)

    # ---------------------------------------------------------------- for the app
    def info(self) -> dict:
        return mode_info(self._settings, self)

    def provider_summary(self, provider: Provider) -> dict:
        return {**provider.status(), "busy": bool(getattr(provider, "busy", False))}


def make_intelligence(settings: Settings) -> Intelligence | None:
    """Both providers and the mode, or None when HOME_LLM_ENABLED is false: then JARVIS only has its rules."""
    return Intelligence(settings) if settings.llm_enabled else None


def mode_info(settings: Settings, intelligence: Intelligence | None, stored: str | None = None) -> dict:
    """What the app shows in Settings. Never a key, a prompt or an error's text."""
    if intelligence is None:
        off = {"allowed": False, "reason": "llm_disabled"}
        return {
            "llm_enabled": False, "configured": "rules", "stored": stored if stored in MODES else None, "selected": "rules",
            "effective": "rules", "notice": None, "cloud_allowed": False,
            "auto_cloud_fallback_allowed": False, "auto_cloud_fallback": False, "auto_cloud_fallback_reason": "llm_disabled",
            "modes": {"local": off, "cloud": off, "auto": off, "rules": {"allowed": True, "reason": None}, "smart": off},
            "providers": None,
        }
    i = intelligence
    fallback = i.fallback_refusal()
    return {
        "llm_enabled": True,
        "configured": settings.configured_mode(),
        "stored": i._stored,
        "selected": i.selected,
        "effective": i.effective,
        "notice": i._notice,
        "cloud_allowed": settings.llm_cloud_allowed,
        "auto_cloud_fallback_allowed": settings.llm_auto_cloud_fallback_allowed,
        "auto_cloud_fallback": fallback is None,
        "auto_cloud_fallback_reason": fallback,
        "modes": {m: {"allowed": i.refusal(m) is None, "reason": i.refusal(m)} for m in MODES},
        "providers": {"local": i.provider_summary(i.local), "cloud": i.provider_summary(i.cloud)},
    }
