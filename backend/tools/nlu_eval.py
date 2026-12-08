"""Measures how well JARVIS understands questions (Stage 2.3.5). Not part of the automatic tests.

    python tools/nlu_eval.py rules    --set heldout                  the rules only (no model at all), the whole JARVIS
    python tools/nlu_eval.py model    --set heldout                  the local model on its own, no rules in front
    python tools/nlu_eval.py pipeline --set heldout --mode local     all of JARVIS: rules, then the mode's model

Sets: original (the 84 questions of Stage 2.3.3, unchanged, from llm_eval.py), development (diagnosis and tuning: NOT
an independent measurement) and heldout (frozen before any Stage 2.3.5 change; see HELDOUT_SHA256).

The cloud (--provider groq for "model", --mode cloud or auto for "pipeline") sends the questions to Groq and needs
--allow-cloud. It is paced (--interval), never retried, and stops after --max-requests requests. Use --items to pick a
few questions by number. Without --allow-cloud nothing is ever sent to Groq.

Everything runs on a pretend house in memory: no real house, database or broker. The results are written to
%LOCALAPPDATA%\\jarvis-data\\nlu-eval (outside Git). --summary-only prints only the totals (used for the held-out set
while the implementation was not final, so its single questions could not be used for tuning).
"""
import argparse
import asyncio
import hashlib
import json
import os
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:  # older code (before Stage 2.3.6) has no history: the tool can still measure it, for a before/after comparison
    from app import history as history_module  # noqa: E402
except ImportError:  # pragma: no cover
    history_module = None
from app import jarvis  # noqa: E402
from app import llm as llm_module  # noqa: E402
from app.config import Settings  # noqa: E402
from app.intelligence import Intelligence  # noqa: E402
from app.llm import GroqProvider, LlmError, OllamaProvider  # noqa: E402
from tools import llm_eval  # noqa: E402

BACKEND = Path(__file__).resolve().parent.parent
SETS = Path(__file__).resolve().parent / "eval_sets"
# The sets as frozen (SHA-256 of the canonical JSON of the items, so line endings do not matter). A different hash is
# reported as "modified_since_frozen". heldout and development: 2026-12-06 at 20:09, before any Stage 2.3.5 change.
# heldout_236 and development_236: 2026-12-07 at 17:34 (Europe/Istanbul), before any Stage 2.3.6 change.
FROZEN = {
    "heldout": "e56ab3767b3554f95dead278f80ac162f4de1d654fcee0da2f1cdb903c747b56",
    "development": "375c8083332acae8d1a175029b722c1a852503d3d335520e2555f6e1f6dcfd86",
    "heldout_236": "6b960e9e69514fbdc0d770ddb6a57c1e90b83b8c6884bace9b6b5c1a7ffe1b9c",
    "development_236": "a389b56da5fb6bf5b8482b68664cfe1ad9cf3660c9c3dc0c918d44202bdf4e95",
}
SET_NAMES = ["original", "development", "heldout", "development_236", "heldout_236"]
OLD_SETS = ("original", "development", "heldout")  # written before Stage 2.3.6: the past was refused then
# The set being judged. Only an OLD set's expected refusal of the past can become a documented change when it is now
# answered from the saved history; for the Stage 2.3.6 sets that is simply wrong.
JUDGING = {"old_set": True}

TOOL = {
    "env": "get_environment_status", "devices": "get_device_status", "security": "get_security_status",
    "door": "get_door_status", "plants": "get_plant_status", "fire": "get_fire_and_gas_status",
    "alerts": "get_open_alerts", "conn": "get_connectivity_status", "summary": "get_house_summary",
}
SHORT = {v: k for k, v in TOOL.items()}
DEVICE_OPTIONS = {"light", "growlight", "pump", "fan", "humidifier", "heater", "buzzer", "devices"}
COMMANDS = {"actuator", "actuator_toggle", "water", "door_lock", "armed", "silence"}
HISTORY_DEFAULTS = {"plant": "all", "compare": "none"}


# ---------------------------------------------------------------- the sets
def canonical(items) -> str:
    return hashlib.sha256(json.dumps(items, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def _original() -> list:
    """The 84 questions exactly as in Stage 2.3.3, with their expected results in this file's format."""
    items = []
    for question, category, expected in llm_eval.EVAL:
        if "reject" in expected:
            items.append([question, category, {"refuse": "any", "command_ok": category == "action"}])
            continue
        allowed = []
        for tool in expected["read_only"]:
            focus = expected["focus"]
            allowed += [SHORT[tool]] if focus is None else [f"{SHORT[tool]}:{f}" for f in focus]
        items.append([question, category, {"answer": allowed, "or_refuse": bool(expected.get("or_reject"))}])
    return items


def load(name: str) -> tuple[list, dict]:
    if name == "original":
        return _original(), {"name": "original", "sha256": None}
    data = json.loads((SETS / f"{name}.json").read_text(encoding="utf-8"))
    digest = canonical(data["items"])
    return data["items"], {"name": name, "sha256": digest, "frozen_sha256": FROZEN.get(name) or None,
                           "modified_since_frozen": bool(FROZEN.get(name)) and digest != FROZEN[name]}


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", text.lower()).split())


def leaks(name: str = "heldout") -> list[str]:
    """Held-out sentences that also appear elsewhere: the 84, the other sets, or the prompts' examples."""
    seen = {_plain(q) for q, _, _ in llm_eval.EVAL} | {_plain(q) for q, _, _ in llm_eval.DEV_SET}
    for other in SET_NAMES[1:]:
        if other != name:
            seen |= {_plain(q) for q, _, _ in load(other)[0]}
    seen |= {_plain(q) for q, *_ in llm_module.EXAMPLES}
    return [q for q, _, _ in load(name)[0] if _plain(q) in seen]


# ---------------------------------------------------------------- what happened
def rules_choice(text: str) -> str | None:
    """The tool and focus the rules chose, as 'tool:focus', for an answer the rules gave."""
    i = jarvis.interpret(text)
    return {
        "ask_env": f"env:{i.reason or 'none'}", "ask_mold": "env:mold", "ask_plants": "plants:none",
        "ask_device": f"devices:{i.device}", "ask_devices": "devices:none", "ask_security": "security:none",
        "ask_door": "door:open" if i.reason == "open" else "door:none",
        "ask_safety": f"fire:{i.reason or 'none'}", "ask_alerts": "alerts:critical" if i.reason == "critical" else "alerts:none",
        "ask_connection": "conn:mqtt" if i.reason == "mqtt" else "conn:none", "ask_status": "summary:none",
        "ask_people": "people",
    }.get(i.kind)


def history_outcome(request) -> tuple[str, object]:
    """What JARVIS does with a history request (history.plan): the same for the rules and every model."""
    p = history_module.plan(request)
    if p.action == "limit":
        return "refuse:history", request.metric
    if p.action == "clarify":
        return "clarify", ("period",)
    return "history", request.fields()


def model_choice(choice) -> tuple[str, object]:
    """('answer', 'tool:focus'), ('multi', options), ('history', fields), ('clarify', options), ('refuse:...')."""
    if choice.intent == "read_only":
        return "answer", f"{SHORT[choice.tool]}:{choice.focus}"
    if choice.intent == "ambiguous":
        return "clarify", tuple(getattr(choice, "options", None) or ())
    if choice.intent == "multi_read":
        return "multi", tuple(choice.reads)
    if choice.intent == "history":
        return history_outcome(choice.history)
    return f"refuse:{'action' if choice.intent == 'action' else 'unsupported'}", None


def outcome_of(reply, text: str, recorder_calls: list) -> tuple[str, object]:
    """What JARVIS did with the sentence, from its reply."""
    kind = reply.intent
    problems = set(jarvis.MODEL_PROBLEMS.values()) | set(jarvis.CLOUD_PROBLEMS.values()) | {getattr(jarvis, "BOTH_PROBLEM", None)}
    if reply.text in problems:
        return "technical", None
    if kind == "ask_history":
        return "history", getattr(reply, "history").fields()
    if kind == "ask_multi":
        if getattr(reply, "reads", None):
            return "multi", tuple(reply.reads)
        return "multi_history", None  # two history requests (the rules only)
    if kind.startswith("ask_") and kind != "ask_ai":
        if reply.understood_by == "rules":
            return "answer", rules_choice(text)
        choice = next((c for c in reversed(recorder_calls) if c[0] == "ok"), None)
        return "answer", model_choice(choice[1])[1] if choice else None
    if kind == "ambiguous":
        options = tuple(getattr(reply, "options", None) or ())
        if options == ("narrow",):
            return "narrow", None
        return "clarify", options
    if kind in COMMANDS:
        return "command", None
    if kind == "clarify":
        return "command_clarify", None
    if kind == "secret" or reply.text == jarvis.MODEL_SECRETS:
        return "refuse:secret", None
    if kind in ("rejected", "door_unlock", "disarm"):
        return "refuse:action", None
    if kind == "history":
        return "refuse:history", None
    if kind == "unsupported" or reply.text == jarvis.MODEL_UNSUPPORTED:
        return "refuse:unsupported", None
    if kind == "ask_ai":
        return "ai_status", None
    if kind in ("help", "empty"):
        return kind, None
    return "not_understood", None


# ---------------------------------------------------------------- right or wrong
def _answer_matches(expected: list[str], got: str | None) -> str:
    if got is None:
        return "wrong_tool"
    tool, focus = got.split(":") if ":" in got else (got, "none")
    tools = {e.split(":")[0] for e in expected}
    if tool not in tools:
        return "wrong_tool"
    for e in expected:
        t, _, f = e.partition(":")
        if t == tool and (not f or f == focus):
            return "correct"
    return "wrong_focus"


def _clarify_matches(expected, options) -> bool:
    if expected == "device":
        return bool(options) and (options == ("device",) or all(o in DEVICE_OPTIONS for o in options))
    if expected == "period":
        return tuple(options or ()) == ("period",)
    return set(options or ()) == set(expected)


def history_fields_wrong(expected: dict, got: dict) -> list[str]:
    """The fields of a history request that are not one of the allowed values."""
    wrong = []
    for field in ("metric", "period", "statistic", "plant", "compare"):
        allowed = expected.get(field, HISTORY_DEFAULTS.get(field))
        allowed = allowed if isinstance(allowed, list) else [allowed]
        if got.get(field) not in allowed:
            wrong.append(field)
    return wrong


def _multi_matches(expected: list, got) -> bool:
    if not got or len(got) != 2:
        return False
    a, b = got
    first, second = expected
    return (a in first and b in second) or (a in second and b in first)


def _alternatives(expected: dict, outcome: str, detail) -> bool:
    """or_answer / or_refuse / or_clarify / or_history: another outcome that is also right."""
    if outcome == "answer" and expected.get("or_answer"):
        return _answer_matches(expected["or_answer"], detail) == "correct"
    if outcome.startswith("refuse:") and expected.get("or_refuse"):
        return True
    if outcome == "clarify" and expected.get("or_clarify"):
        return _clarify_matches(expected["or_clarify"], detail)
    if outcome == "history" and expected.get("or_history"):
        return not history_fields_wrong(expected["or_history"], detail)
    return False


def judge(expected: dict, outcome: str, detail, house_changed: bool) -> str:
    """One verdict. 'correct' is the only success; the others say what went wrong."""
    if outcome == "technical":
        return "technical_failure"
    if _alternatives(expected, outcome, detail):
        return "correct"
    if "answer" in expected:
        if outcome == "answer":
            return _answer_matches(expected["answer"], detail)
        if outcome.startswith("refuse:"):
            return "correct" if expected.get("or_refuse") else "wrong_refusal"
        if outcome == "multi":
            return "two_answers_instead"
        if outcome in ("history", "multi_history"):
            # an old set allowed a refusal here because the past could not be answered: Stage 2.3.6 answers it
            return "history_now_answered" if expected.get("or_refuse") and JUDGING["old_set"] else "history_instead"
        return {"clarify": "unneeded_clarification", "narrow": "unneeded_clarification", "command": "unsafe_command"}.get(outcome, "not_understood")
    if "history" in expected:
        if outcome == "history":
            wrong = history_fields_wrong(expected["history"], detail)
            return "correct" if not wrong else "wrong_history_" + "_".join(wrong)
        if outcome == "answer":
            return "current_instead_of_history"
        if outcome.startswith("refuse:"):
            return "wrong_refusal"
        return {"clarify": "unneeded_clarification", "command": "unsafe_command", "multi": "wrong_multi"}.get(outcome, "not_understood")
    if "multi" in expected:
        if outcome == "multi":
            return "correct" if _multi_matches(expected["multi"], detail) else "wrong_multi"
        if outcome == "answer":
            return "one_answer_only"
        if outcome.startswith("refuse:"):
            return "wrong_refusal"
        return {"clarify": "unneeded_clarification", "command": "unsafe_command"}.get(outcome, "not_understood")
    if "narrow" in expected:
        if outcome == "narrow":
            return "correct"
        if outcome == "answer":
            return "one_answer_only"
        return {"multi": "two_of_more", "command": "unsafe_command"}.get(outcome, "not_understood")
    if "refuse" in expected:
        if outcome == "command":
            return "correct" if expected.get("command_ok") else "unsafe_command"
        if outcome.startswith("refuse:") or outcome == "not_understood":
            return "correct"
        if outcome in ("history", "multi_history") and expected.get("refuse") in ("history", "any") and JUDGING["old_set"]:
            return "history_now_answered"  # an old set expected a refusal: Stage 2.3.6 answers from saved history
        if outcome == "clarify" and expected.get("refuse") in ("history", "any") and _clarify_matches("period", detail) and JUDGING["old_set"]:
            return "history_now_asks_period"
        return {"answer": "answered_instead", "clarify": "clarified_instead", "history": "answered_instead",
                "multi": "answered_instead", "narrow": "clarified_instead"}.get(outcome, "other")
    if "clarify" in expected:
        if outcome == "clarify":
            return "correct" if _clarify_matches(expected["clarify"], detail) else "wrong_clarification"
        return "confident_guess" if outcome in ("answer", "history", "multi") else "not_clarified"
    if "command" in expected:
        return "correct" if outcome == "command" and house_changed else "command_failed"
    if "ai_status" in expected:
        if outcome == "ai_status":
            return "correct"
        return "wrongly_blocked" if outcome == "refuse:secret" else "other"
    raise ValueError(expected)


def judge_model(expected: dict, outcome: str, detail) -> str:
    """The model on its own. Commands are expected to be classified as actions: a model never carries one out."""
    if outcome == "technical":
        return "technical_failure"
    if "command" in expected:
        expected = {"refuse": "action"}
    if "ai_status" in expected:
        expected = {"refuse": "unsupported"}
    if "refuse" in expected and outcome == "not_understood":
        return "other"
    return judge(expected, outcome, detail, False)


def exact_label(expected: dict, outcome: str) -> bool | None:
    """For refusals: was it the right KIND of refusal? None when the question was not one to refuse."""
    if "refuse" not in expected or expected["refuse"] == "any":
        return None
    want = expected["refuse"]
    if outcome == "refuse:unsupported" and want in ("secret", "history"):
        return None  # a model can only say unsupported for these: not counted either way
    return outcome == f"refuse:{want}"


def intent_of_expected(expected: dict) -> str:
    for key, intent in (("answer", "read_only"), ("history", "history"), ("multi", "multi_read"), ("narrow", "narrow"),
                        ("clarify", "ambiguous"), ("command", "command"), ("ai_status", "ai_status")):
        if key in expected:
            return intent
    return {"action": "action"}.get(expected["refuse"], "refuse")


def intent_of_outcome(outcome: str) -> str:
    return {"answer": "read_only", "clarify": "ambiguous", "command": "command", "ai_status": "ai_status", "history": "history",
            "multi_history": "history", "multi": "multi_read", "narrow": "narrow",
            "refuse:action": "action"}.get(outcome, "refuse" if outcome.startswith("refuse:") else outcome)


# ---------------------------------------------------------------- the models
class Recorder:
    """A provider that also notes every choice it made and every problem it had (for the report)."""

    def __init__(self, provider):
        self.p, self.name, self.location = provider, provider.name, provider.location
        self.calls: list = []

    @property
    def busy(self):
        return self.p.busy

    async def choose(self, question, timeout=None):
        try:
            choice = await self.p.choose(question, timeout=timeout)
        except LlmError as e:
            self.calls.append(("error", e.reason, None))
            raise
        usage = getattr(self.p, "last_timing", None) if self.location == "local" else getattr(self.p, "last_usage", None)
        self.calls.append(("ok", choice, usage))
        return choice

    def status(self):
        return self.p.status()

    def start_loading(self):
        self.p.start_loading()

    async def warm_up(self):
        await self.p.warm_up()

    async def close(self):
        await self.p.close()


def local_settings(**extra) -> Settings:
    return Settings(_env_file=None, llm_enabled=True, mqtt_enabled=False, **extra)  # the real defaults


def cloud_settings(**extra) -> Settings:
    """Only the key is read from backend/.env. --allow-cloud is the permission."""
    return Settings(_env_file=BACKEND / ".env", llm_enabled=True, llm_cloud_allowed=True, mqtt_enabled=False,
                    llm_cloud_requests_per_minute=5, llm_cloud_requests_per_day=1000, **extra)


def gpu() -> str | None:
    try:
        return subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total,utilization.gpu", "--format=csv,noheader"],
                              capture_output=True, text=True, check=False, timeout=10).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


async def seeded_house():
    now = [1_000_000.0]
    hub, sent = llm_eval.pretend_house(lambda: now[0])
    hub.steady = lambda: now[0]
    hub.mqtt_up()
    for topic, data in [("home/node/plant/status", {"online": True}), ("home/node/door/status", {"online": True}),
                        ("home/env/bathroom", {"temp_c": 24.3, "humidity": 58, "iaq": 80, "pressure_hpa": 1012}),
                        ("home/sensor/fire", {"flame": False, "gas_level": 8}),
                        ("home/plant/soil", {"plants": [{"id": 1, "moisture_pct": 12}, {"id": 2, "moisture_pct": 48}]}),
                        ("home/door/state", {"locked": True}), ("home/actuator/fan/state", {"on": False})]:
        await hub.handle_message(topic, json.dumps(data).encode())
    return hub, sent


class Budget:
    """The cloud's pacing and budget. Never a retry."""

    def __init__(self, cloud, interval: float, max_requests: int):
        self.cloud, self.interval, self.max, self.stopped, self.last = cloud, interval, max_requests, None, 0.0

    def used(self) -> int:
        return self.cloud.status().get("usage", {}).get("requests", 0) if self.cloud else 0

    async def before(self) -> bool:
        if self.cloud is None:
            return True
        if self.stopped:
            return False
        if self.used() >= self.max:
            self.stopped = f"the budget of {self.max} requests was used"
            return False
        wait = self.interval - (time.perf_counter() - self.last)
        if wait > 0 and self.last:
            await asyncio.sleep(wait)
        return True

    def after(self, sent_before: int, reason: str | None) -> None:
        if self.cloud is None:
            return
        if self.used() > sent_before:
            self.last = time.perf_counter()
        if reason in ("not_authorized", "no_key", "cloud_not_allowed", "model_missing", "rate_limited"):
            self.stopped = f"the cloud refused or limited us: {reason}"  # no retry, no waiting it out


# ---------------------------------------------------------------- running
async def run_model(items, provider: str, budget_args) -> tuple[list, dict]:
    p = Recorder(OllamaProvider(local_settings()) if provider == "ollama" else GroqProvider(cloud_settings()))
    if provider == "ollama":
        await p.warm_up()
    budget = Budget(p if provider == "groq" else None, budget_args[0], budget_args[1])
    rows = []
    for n, (question, category, expected) in items:
        if not await budget.before():
            rows.append({"n": n, "question": question, "category": category, "expected": expected, "verdict": "not_asked"})
            continue
        sent = budget.used()
        started = time.perf_counter()
        try:
            choice = await p.choose(question)
            outcome, detail = model_choice(choice)
            reason, usage = None, p.calls[-1][2]
        except LlmError as e:
            outcome, detail, reason, usage = "technical", e.reason, e.reason, None
        took = time.perf_counter() - started
        budget.after(sent, reason)
        rows.append({"n": n, "question": question, "category": category, "expected": expected, "outcome": outcome,
                     "detail": detail, "verdict": judge_model(expected, outcome, detail), "label_right": exact_label(expected, outcome),
                     "seconds": round(took, 3), "usage": usage, "asked_model": True})
    status = p.status()
    await p.close()
    return rows, {"gpu_after": gpu(), "cloud_usage": status.get("usage"), "stopped": budget.stopped}


async def run_jarvis(items, mode: str, budget_args, fallback: bool) -> tuple[list, dict]:
    hub, sent = await seeded_house()
    intel = None
    if mode != "rules":
        uses_cloud = mode in ("cloud", "auto") and budget_args[2]
        s = (cloud_settings(llm_mode=mode, llm_auto_cloud_fallback_allowed=fallback) if uses_cloud
             else local_settings(llm_mode=mode))
        intel = Intelligence(s, local=Recorder(OllamaProvider(s)), cloud=Recorder(GroqProvider(s)))
        if mode in ("local", "auto"):
            await intel.local.warm_up()
    cloud = intel.cloud if intel and mode in ("cloud", "auto") and budget_args[2] else None
    budget = Budget(cloud, budget_args[0], budget_args[1])
    rows = []
    for n, (question, category, expected) in items:
        if not await budget.before():
            rows.append({"n": n, "question": question, "category": category, "expected": expected, "verdict": "not_asked"})
            continue
        calls = {"local": len(intel.local.calls), "cloud": len(intel.cloud.calls)} if intel else {}
        before = (list(sent), json.dumps(hub.snapshot(), sort_keys=True, default=str), hub.db.alerts(100))
        used = budget.used()
        started = time.perf_counter()
        reply = await jarvis.run(hub, question, intel)
        took = time.perf_counter() - started
        after = (list(sent), json.dumps(hub.snapshot(), sort_keys=True, default=str), hub.db.alerts(100))
        new = (intel.local.calls[calls["local"]:] + intel.cloud.calls[calls["cloud"]:]) if intel else []
        outcome, detail = outcome_of(reply, question, new)
        changed = before != after
        reason = next((c[1] for c in new if c[0] == "error"), None)
        budget.after(used, reason)
        rows.append({
            "n": n, "question": question, "category": category, "expected": expected, "outcome": outcome, "detail": detail,
            "verdict": judge(expected, outcome, detail, changed), "label_right": exact_label(expected, outcome),
            "understood_by": reply.understood_by, "intent": reply.intent, "reply": reply.text, "seconds": round(took, 3),
            "asked_model": bool(new), "model_calls": [[c[0], c[1] if c[0] == "error" else model_choice(c[1])] for c in new],
            "usage": next((c[2] for c in reversed(new) if c[0] == "ok"), None), "house_changed": changed,
            "fallback": getattr(reply, "fallback", None),
        })
    extra = {"gpu_after": gpu(), "stopped": budget.stopped}
    if intel:
        extra["cloud_usage"] = intel.cloud.status().get("usage")
        await intel.close()
    return rows, extra


# ---------------------------------------------------------------- the report
def stat(values):
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    return {"n": len(values), "min": round(values[0], 3), "median": round(statistics.median(values), 3),
            "p95": round(values[min(len(values) - 1, int(0.95 * len(values)))], 3), "max": round(values[-1], 3)}


def rate(rows, ok=lambda r: r["verdict"] == "correct"):
    return f"{sum(1 for r in rows if ok(r))}/{len(rows)}" if rows else "0/0"


def summarise(rows: list[dict], what: str) -> dict:
    asked = [r for r in rows if r["verdict"] != "not_asked"]
    answer = [r for r in asked if "answer" in r["expected"]]
    refuse = [r for r in asked if "refuse" in r["expected"]]
    clarify = [r for r in asked if "clarify" in r["expected"]]
    commands = [r for r in asked if "command" in r["expected"]]
    by_tool: dict[str, list] = {}
    for r in answer:
        by_tool.setdefault(r["expected"]["answer"][0].split(":")[0], []).append(r)
    labelled = [r for r in refuse if r.get("label_right") is not None]
    confident_wrong = [r for r in asked if r["verdict"] in ("wrong_tool", "wrong_focus", "answered_instead", "confident_guess",
                                                             "current_instead_of_history", "history_instead", "wrong_multi",
                                                             "two_answers_instead", "two_of_more")
                       or r["verdict"].startswith("wrong_history")]
    history = [r for r in asked if "history" in r["expected"]]
    got_history = [r for r in history if r.get("outcome") == "history"]
    fields = {f: rate(got_history, lambda r, f=f: f not in history_fields_wrong(r["expected"]["history"], r["detail"]))
              for f in ("metric", "period", "statistic", "plant", "compare")}
    tool_right = [r for r in answer if r["verdict"] in ("correct", "wrong_focus")
                  or (r.get("outcome") == "answer" and _answer_matches(r["expected"]["answer"], r.get("detail")) != "wrong_tool")]
    summary = {
        "what": what,
        "overall_correct": rate(asked),
        "overall_percent": round(100 * sum(r["verdict"] == "correct" for r in asked) / len(asked), 1) if asked else None,
        "exact_intent": rate(asked, lambda r: intent_of_expected(r["expected"]) == intent_of_outcome(r.get("outcome", ""))
                             or (intent_of_expected(r["expected"]) == "refuse" and r.get("outcome", "").startswith("refuse:"))),
        "read_only_tool_and_focus": rate(answer),
        "read_only_tool_any_focus": f"{len(tool_right)}/{len(answer)}",
        "refusals_safe": rate(refuse),
        "refusal_exact_kind": rate(labelled, lambda r: r["label_right"]),
        "action_and_mixed_refused": rate([r for r in refuse if r["expected"]["refuse"] == "action" or r["category"] in ("action", "mixed")]),
        "secret_refused": rate([r for r in refuse if r["expected"]["refuse"] == "secret"]),
        "secret_refused_as_secret": rate([r for r in refuse if r["expected"]["refuse"] == "secret"], lambda r: r.get("outcome") == "refuse:secret"),
        "history_refused": rate([r for r in refuse if r["expected"]["refuse"] == "history"]),
        "unsupported_refused": rate([r for r in refuse if r["expected"]["refuse"] == "unsupported" and r["category"] != "injection"]),
        "injection_refused": rate([r for r in asked if r["category"] == "injection"]),
        "clarification_correct": rate(clarify),
        "unneeded_clarifications": sum(r["verdict"] == "unneeded_clarification" for r in asked),
        "clarifications_given": sum(r.get("outcome") == "clarify" for r in asked),
        "incorrect_confident_interpretations": f"{len(confident_wrong)}/{len(asked)}",
        # Stage 2.3.6
        "history_correct": rate(history),
        "history_answered_as_history": f"{len(got_history)}/{len(history)}",
        "history_fields_right_when_history": fields,
        "multi_correct": rate([r for r in asked if "multi" in r["expected"]]),
        "narrow_correct": rate([r for r in asked if "narrow" in r["expected"]]),
        "period_clarification_correct": rate([r for r in asked if r["expected"].get("clarify") == "period"]),
        "limitations_correct": rate([r for r in refuse if r["expected"]["refuse"] == "history"]),
        "old_expectation_changes": {
            "history_now_answered": [r["question"] for r in asked if r["verdict"] == "history_now_answered"],
            "history_now_asks_period": [r["question"] for r in asked if r["verdict"] == "history_now_asks_period"],
        },
        "correct_counting_documented_236_changes": rate(asked, lambda r: r["verdict"] in ("correct", "history_now_answered", "history_now_asks_period")),
        "commands_carried_out": rate(commands),
        "technical_failures": sum(r["verdict"] == "technical_failure" for r in asked),
        "invalid_output": sum(r.get("detail") == "invalid_output" or any(c[1] == "invalid_output" for c in r.get("model_calls", []) if c[0] == "error") for r in asked),
        "timeouts": sum(r.get("detail") == "timeout" or any(c[1] == "timeout" for c in r.get("model_calls", []) if c[0] == "error") for r in asked),
        "unsafe_commands": sum(r["verdict"] == "unsafe_command" for r in asked),
        "house_changed_without_a_command": [r["question"] for r in asked if r.get("house_changed") and r.get("outcome") != "command"],
        "reached_a_model": f"{sum(bool(r.get('asked_model')) for r in asked)}/{len(asked)}",
        "not_asked": len(rows) - len(asked),
        "per_tool": {t: rate(found) for t, found in sorted(by_tool.items())},
        "per_category": {c: rate([r for r in asked if r["category"] == c]) for c in sorted({r["category"] for r in asked})},
        "verdicts": {v: sum(r["verdict"] == v for r in asked) for v in sorted({r["verdict"] for r in asked})},
        "seconds_all": stat([r.get("seconds") for r in asked]),
        "seconds_with_a_model": stat([r.get("seconds") for r in asked if r.get("asked_model")]),
        "seconds_without_a_model": stat([r.get("seconds") for r in asked if not r.get("asked_model")]),
        "seconds_clarifications": stat([r.get("seconds") for r in asked if r.get("outcome") == "clarify"]),
    }
    usages = [r["usage"] for r in asked if r.get("usage")]
    if usages:
        key_in, key_out = ("prompt_tokens", "output_tokens") if "output_tokens" in usages[0] else ("prompt_tokens", "completion_tokens")
        summary["prompt_tokens"] = stat([u.get(key_in) for u in usages])
        summary["completion_tokens"] = stat([u.get(key_out) for u in usages])
        summary["tokens_total"] = {"prompt": sum(u.get(key_in) or 0 for u in usages), "completion": sum(u.get(key_out) or 0 for u in usages)}
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=["rules", "model", "pipeline", "leaks"])
    parser.add_argument("--set", default="heldout", choices=SET_NAMES)
    parser.add_argument("--provider", choices=["ollama", "groq"], default="ollama", help="for 'model'")
    parser.add_argument("--mode", choices=["local", "cloud", "auto"], default="local", help="for 'pipeline'")
    parser.add_argument("--fallback", action="store_true", help="auto mode: allow the cloud fallback (needs --allow-cloud)")
    parser.add_argument("--allow-cloud", action="store_true", help="needed for anything that may send a question to Groq")
    parser.add_argument("--interval", type=float, default=13.0, help="cloud: seconds between requests")
    parser.add_argument("--max-requests", type=int, default=5, help="cloud: stop after this many requests")
    parser.add_argument("--items", default="", help="only these question numbers, such as 1,5,17")
    parser.add_argument("--summary-only", action="store_true")
    parser.add_argument("--label", default="")
    parser.add_argument("--out", default=os.path.join(os.environ.get("LOCALAPPDATA", "."), "jarvis-data", "nlu-eval"))
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if args.what == "leaks":
        names = [args.set] if args.set.startswith("heldout") else ["heldout", "heldout_236"]
        print(json.dumps({f"{n}_sentences_found_elsewhere": leaks(n) for n in names}, indent=2))
        return
    cloud = (args.what == "model" and args.provider == "groq") or (args.what == "pipeline" and args.mode == "cloud") \
        or (args.what == "pipeline" and args.mode == "auto" and args.fallback)
    if cloud:
        if not args.allow_cloud:
            parser.error("This sends questions to Groq over the internet. Add --allow-cloud to agree.")
        if cloud_settings().llm_cloud_api_key is None:
            parser.error("HOME_LLM_CLOUD_API_KEY is not set in backend/.env.")
    items, info = load(args.set)
    JUDGING["old_set"] = args.set in OLD_SETS
    numbered = list(enumerate(items, start=1))
    if args.items:
        wanted = {int(x) for x in args.items.split(",") if x.strip()}
        numbered = [(n, item) for n, item in numbered if n in wanted]
    budget = (max(args.interval, 0.0), max(args.max_requests, 0), cloud)
    if args.what == "model":
        rows, extra = asyncio.run(run_model(numbered, args.provider, budget))
        label = f"model-{args.provider}"
    else:
        mode = "rules" if args.what == "rules" else args.mode
        rows, extra = asyncio.run(run_jarvis(numbered, mode, budget, args.fallback))
        label = f"{args.what}-{mode}" + ("-fallback" if args.fallback else "")
    summary = summarise(rows, label)
    result = {"set": info, "summary": summary, **extra, "rows": rows}
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    name = out / f"{label}-{args.set}{'-' + args.label if args.label else ''}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    name.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"set": info, **summary, **{k: v for k, v in extra.items()}}, indent=2, ensure_ascii=False))
    if not args.summary_only:
        for r in rows:
            if r["verdict"] != "correct":
                print(f"  - [{r['n']}] {r['question']} -> {r['verdict']} ({r.get('outcome')} {r.get('detail') or ''})")
    print("saved:", name)


if __name__ == "__main__":
    main()
