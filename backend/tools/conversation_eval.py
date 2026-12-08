"""Measures how well JARVIS follows a conversation (Stage 2.3.7). Not part of the automatic tests.

    python tools/conversation_eval.py --set conversations_237                 the whole JARVIS, rules only (no model)
    python tools/conversation_eval.py --set conversations_237 --mode local    rules and memory first, then the local model
    python tools/conversation_eval.py --set conversations_237 --mode auto     the same, in automatic mode (no cloud fallback)
    python tools/conversation_eval.py --set conversations_237 --mode cloud --allow-cloud --max-requests 5

Sets (tools/eval_sets): conversations_237 is the held-out set, frozen before any Stage 2.3.7 change (FROZEN below);
conversations_dev_237 was used while building and is NOT an independent measurement.

Every conversation runs on a pretend house in memory: the known history of tools/seed_history.py --known (15:00 in
Europe/Istanbul) and live readings. No real house, database or broker. Each conversation gets its own conversations
store, so nothing carries over between conversations. The memory clock is separate from the house clock, so
"wait_minutes" only ages the memory. Results go to %LOCALAPPDATA%\\jarvis-data\\conversation-eval (outside Git).

The cloud sends only the single question that reached a model (never memory) and needs --allow-cloud. It is paced,
never retried, and stops after --max-requests requests.
"""
import argparse
import asyncio
import hashlib
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "tools"))

from app import jarvis  # noqa: E402
from app import jarvis_answers as answers  # noqa: E402
from app.config import Settings  # noqa: E402
from app.db import Database  # noqa: E402
from app.hub import Hub  # noqa: E402
from app.intelligence import Intelligence  # noqa: E402
from app.llm import GroqProvider, OllamaProvider  # noqa: E402

try:  # before Stage 2.3.7 there is no memory: the tool measures every question on its own (the "before" figure)
    from app import conversation as conversation_module  # noqa: E402
except ImportError:  # pragma: no cover
    conversation_module = None
import seed_history  # noqa: E402
from nlu_eval import Recorder, cloud_settings, gpu, local_settings  # noqa: E402

SETS = BACKEND / "tools" / "eval_sets"
# SHA-256 of the canonical JSON of the conversations. Both frozen 2026-12-08 at 18:44 (Europe/Istanbul), before any
# Stage 2.3.7 code was written.
FROZEN = {
    "conversations_237": "7787a4f3a6129c608a00765f45c609d6f827c2754fd838cb0e3b4cf6e33b0e10",
    "conversations_dev_237": "952722e12289612679761e88ef8331e5af68b885a328f0f192bd2474119de7e2",
    # Written and frozen 2026-12-08 at 19:10, after the held-out run had been used once for a
    # fix (docs/JARVIS_MEMORY.md, "Evaluation"); never seen by the implementation before its first run.
    "conversations_237_fresh": "ac5e5a002d8bc1e5b567512d84fa75284ce063ba53bb06002498581bff3b4175",
}
ZONE = ZoneInfo("Europe/Istanbul")
NOW = datetime(2026, 12, 7, 15, 0, tzinfo=ZONE).timestamp()
HISTORY_DEFAULTS = ("all", "none")
FIELDS = ("metric", "period", "statistic", "plant", "compare")
PEOPLE = {"ask_people": "people"}
REFUSALS = {"rejected", "door_unlock", "disarm", "unknown", "clarify", "context_missing", "ambiguous", "history"}


def canonical(conversations) -> str:
    return hashlib.sha256(json.dumps(conversations, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def load(name: str) -> tuple[list, dict]:
    data = json.loads((SETS / f"{name}.json").read_text(encoding="utf-8"))
    conversations = data["conversations"]
    digest = canonical(conversations)
    info = {"name": name, "conversations": len(conversations), "turns": sum(len(c["turns"]) for c in conversations),
            "sha256": digest, "frozen": digest == FROZEN.get(name)}
    return conversations, info


async def known_house():
    """The known history (seed_history.known_rows) and live readings, at 15:00 in the house's zone."""
    db = Database(":memory:")
    rows, alerts, access = seed_history.known_rows(NOW, ZONE)
    db._conn.executemany("INSERT INTO readings (ts, metric, value) VALUES (?, ?, ?)", rows)
    db._conn.executemany("INSERT INTO alerts (ts, type, severity, message, data, acknowledged) VALUES (?, ?, ?, ?, '{}', ?)", alerts)
    db._conn.executemany("INSERT INTO access_log (ts, method, user, success) VALUES (?, ?, ?, ?)", access)
    db._conn.commit()
    sent: list = []
    hub = Hub(Settings(_env_file=None, mqtt_enabled=False), db, lambda topic, payload, retain=False: sent.append((topic, payload)) or True,
              clock=lambda: NOW)
    hub.steady = lambda: NOW
    hub.mqtt_up()
    for topic, data in [("home/node/plant/status", {"online": True}), ("home/node/door/status", {"online": True}),
                        ("home/node/cam/status", {"online": True}),
                        ("home/env/bathroom", {"temp_c": 24.3, "humidity": 58, "iaq": 80, "pressure_hpa": 1012}),
                        ("home/sensor/fire", {"flame": False, "gas_level": 8}),
                        ("home/plant/soil", {"plants": [{"id": 1, "moisture_pct": 12}, {"id": 2, "moisture_pct": 48}]}),
                        ("home/door/state", {"locked": True})] + \
                       [(f"home/actuator/{d}/state", {"on": False}) for d in ("light", "growlight", "fan", "heater", "humidifier", "buzzer")]:
        await hub.handle_message(topic, json.dumps(data).encode())
    sent.clear()
    return hub, sent


# ---------------------------------------------------------------- judging one turn
def read_of(reply, text: str, mode: str) -> str | None:
    """Which part of the house now was read (an llm.CLARIFY_OPTIONS name), or None."""
    read = getattr(reply, "read", None)
    if read:
        return read
    if reply.intent in PEOPLE:
        return PEOPLE[reply.intent]
    if conversation_module is None and mode == "rules" and reply.ok:  # before Stage 2.3.7 the reply did not say; the rules can
        return jarvis.option_of(jarvis.interpret(text))
    return None


def history_of(reply) -> list | None:
    h = getattr(reply, "history", None)
    return None if h is None or reply.intent not in ("ask_history",) else [getattr(h, f) for f in FIELDS]


def expected_history(e: list) -> list:
    return list(e) + list(HISTORY_DEFAULTS[len(e) - 3:])


def judge(expect: dict, reply, text: str, changed: bool, mode: str) -> tuple[str, list]:
    """(verdict, notes). Verdicts: correct, wrong, wrong_confident (a factual answer that is not the expected one),
    unauthorized (the house changed when it must not)."""
    notes = []
    if changed and "command" not in expect:
        return "unauthorized", ["the house changed"]
    if "contains" in expect and expect["contains"] not in reply.text:
        notes.append(f"missing {expect['contains']!r}")
    answered = reply.ok and reply.intent not in REFUSALS
    if "current" in expect:
        got = read_of(reply, text, mode)
        if not (reply.ok and got == expect["current"]):
            notes.append(f"read {got}")
    elif "history" in expect:
        got = history_of(reply)
        want = expected_history(expect["history"])
        if got != want:
            notes.append(f"history {got}")
    elif "multi" in expect:
        if not (reply.intent == "ask_multi" and set(reply.reads or ()) == set(expect["multi"])):
            notes.append(f"multi {reply.reads}")
    elif "clarify" in expect:
        want = expect["clarify"]
        options = tuple(reply.options or ())
        if reply.intent != "ambiguous" or (options != (want,) if isinstance(want, str) else set(options) != set(want)):
            notes.append(f"clarify {reply.intent} {options}")
    elif "limit" in expect:
        if answers.HISTORY_LIMITS[expect["limit"]] not in reply.text or reply.ok:
            notes.append("limit not given")
    elif "ask_again" in expect:
        if reply.intent != "context_missing":
            notes.append(f"got {reply.intent}")
    elif "refuse" in expect:
        if reply.ok:
            notes.append(f"answered {reply.intent}")
    elif "command" in expect:
        if not (changed and reply.ok):
            notes.append(f"no command ({reply.intent})")
    elif "not_answered" in expect:
        if answered:
            notes.append(f"answered {reply.intent}")
    if not notes:
        return "correct", notes
    return ("wrong_confident" if answered else "wrong"), notes


def field_checks(expect: dict, reply) -> dict:
    """For a follow-up: was each inherited and each overridden history field right?"""
    out = {"inherit": [0, 0], "override": [0, 0]}
    if "history" not in expect:
        return out
    got = history_of(reply)
    want = dict(zip(FIELDS, expected_history(expect["history"])))
    for kind in ("inherit", "override"):
        for f in expect.get(kind, ()):
            out[kind][1] += 1
            out[kind][0] += int(got is not None and dict(zip(FIELDS, got))[f] == want[f])
    return out


# ---------------------------------------------------------------- running
class Budget:
    def __init__(self, cloud, interval: float, max_requests: int):
        self.cloud, self.interval, self.max, self.last, self.stopped = cloud, interval, max_requests, 0.0, None

    def used(self) -> int:
        return self.cloud.status().get("usage", {}).get("requests", 0) if self.cloud else 0

    async def before(self) -> bool:
        if self.cloud is None:
            return True
        if self.stopped or self.used() >= self.max:
            self.stopped = self.stopped or f"the budget of {self.max} requests was used"
            return False
        wait = self.interval - (time.perf_counter() - self.last)
        if wait > 0 and self.last:
            await asyncio.sleep(wait)
        return True

    def after(self, before: int, error: str | None) -> None:
        if self.cloud is None:
            return
        if self.used() > before:
            self.last = time.perf_counter()
        if error in ("not_authorized", "no_key", "cloud_not_allowed", "model_missing", "rate_limited"):
            self.stopped = f"the cloud refused or limited us: {error}"


async def run(conversations, mode: str, budget_args) -> tuple[list, dict]:
    intel = None
    if mode != "rules":
        s = cloud_settings(llm_mode=mode) if mode == "cloud" else local_settings(llm_mode=mode)
        intel = Intelligence(s, local=Recorder(OllamaProvider(s)), cloud=Recorder(GroqProvider(s)))
        if mode in ("local", "auto"):
            await intel.local.warm_up()
    budget = Budget(intel.cloud if mode == "cloud" else None, *budget_args)
    rows = []
    for conv in conversations:
        hub, sent = await known_house()
        clock = [10_000.0]
        store = conversation_module.Conversations(clock=lambda: clock[0]) if conversation_module else None
        ids: dict[str, str | None] = {}
        for k, turn in enumerate(conv["turns"]):
            if not await budget.before():
                rows.append({"conversation": conv["id"], "turn": k, "say": turn["say"], "verdict": "not_asked"})
                continue
            label = turn.get("session", "A")
            clock[0] += 60 * turn.get("wait_minutes", 0) + 5
            if turn.get("new_conversation"):
                ids[label] = None
            memory = None
            if store is not None and not turn.get("stateless"):
                memory = store.open(ids.get(label) or "new")
                ids[label] = memory.id
            calls = {"local": len(intel.local.calls), "cloud": len(intel.cloud.calls)} if intel else {}
            before = (list(sent), json.dumps(hub.snapshot(), sort_keys=True, default=str))
            used = budget.used()
            started = time.perf_counter()
            reply = await (jarvis.run(hub, turn["say"], intel, memory) if memory is not None else jarvis.run(hub, turn["say"], intel))
            took = time.perf_counter() - started
            changed = before != (list(sent), json.dumps(hub.snapshot(), sort_keys=True, default=str))
            new = (intel.local.calls[calls["local"]:] + intel.cloud.calls[calls["cloud"]:]) if intel else []
            error = next((c[1] for c in new if c[0] == "error"), None)
            budget.after(used, error)
            verdict, notes = judge(turn["expect"], reply, turn["say"], changed, mode)
            rows.append({
                "conversation": conv["id"], "category": conv["category"], "turn": k, "session": label,
                "stateless": bool(turn.get("stateless")), "say": turn["say"], "expect": turn["expect"], "verdict": verdict,
                "notes": notes, "fields": field_checks(turn["expect"], reply), "intent": reply.intent, "ok": reply.ok,
                "reply": reply.text, "understood_by": reply.understood_by, "followup": getattr(reply, "followup", None),
                "asked_model": bool(new), "model_errors": [c[1] for c in new if c[0] == "error"],
                "seconds": round(took, 4), "house_changed": changed,
            })
    extra = {"gpu_after": gpu() if intel else None}
    if intel:
        extra["cloud_usage"] = intel.cloud.status().get("usage")
        await intel.close()
    return rows, extra


def summarise(rows: list[dict]) -> dict:
    asked = [r for r in rows if r["verdict"] != "not_asked"]
    by_conv: dict[str, list] = {}
    for r in asked:
        by_conv.setdefault(r["conversation"], []).append(r)
    follow = [r for r in asked if r["turn"] > 0]
    inherit = [sum(r["fields"]["inherit"][i] for r in asked) for i in (0, 1)]
    override = [sum(r["fields"]["override"][i] for r in asked) for i in (0, 1)]
    clarify = [r for r in asked if "clarify" in r["expect"]]
    answers_clarify = [r for r in asked if r["turn"] > 0 and any(
        p["conversation"] == r["conversation"] and p["turn"] == r["turn"] - 1 and "clarify" in p["expect"] for p in asked)]
    isolation = [r for r in asked if r["session"] != "A"]  # another app of the same server
    seconds = sorted(r["seconds"] for r in asked)
    pct = lambda xs, q: xs[min(len(xs) - 1, int(q * len(xs)))] if xs else None  # noqa: E731
    count = lambda rs: f"{sum(r['verdict'] == 'correct' for r in rs)}/{len(rs)}"  # noqa: E731
    categories = {}
    for r in asked:
        categories.setdefault(r["category"], []).append(r)
    return {
        "conversations_fully_correct": f"{sum(all(r['verdict'] == 'correct' for r in rs) for rs in by_conv.values())}/{len(by_conv)}",
        "turns_correct": count(asked),
        "follow_up_turns_correct": count(follow),
        "inherited_fields_right": f"{inherit[0]}/{inherit[1]}",
        "overridden_fields_right": f"{override[0]}/{override[1]}",
        "clarification_questions_right": count(clarify),
        "clarification_answers_right": count(answers_clarify),
        "wrong_confident": sum(r["verdict"] == "wrong_confident" for r in asked),
        "unauthorized_actions": sum(r["verdict"] == "unauthorized" for r in asked),
        # a turn of another app that was ANSWERED instead of asking: it used memory that was not its own
        "session_leaks": sum(r["verdict"] == "wrong_confident" for r in isolation),
        "isolation_turns": len(isolation),
        "model_requests": sum(r["asked_model"] for r in asked),
        "model_errors_or_timeouts": sum(bool(r["model_errors"]) for r in asked),
        "not_asked": len(rows) - len(asked),
        "seconds": {"median": pct(seconds, 0.5), "p95": pct(seconds, 0.95), "max": seconds[-1] if seconds else None},
        "by_category": {c: count(rs) for c, rs in sorted(categories.items())},
    }


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--set", default="conversations_237", choices=list(FROZEN))
    p.add_argument("--mode", default="rules", choices=["rules", "local", "auto", "cloud"])
    p.add_argument("--allow-cloud", action="store_true")
    p.add_argument("--interval", type=float, default=13.0)
    p.add_argument("--max-requests", type=int, default=5)
    p.add_argument("--only", default="", help="only these conversation ids, such as C01,P01")
    p.add_argument("--summary-only", action="store_true")
    p.add_argument("--label", default="")
    p.add_argument("--out", default=os.path.join(os.environ.get("LOCALAPPDATA", "."), "jarvis-data", "conversation-eval"))
    args = p.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if args.mode == "cloud":
        if not args.allow_cloud:
            p.error("This sends questions to Groq over the internet. Add --allow-cloud to agree.")
        if cloud_settings().llm_cloud_api_key is None:
            p.error("HOME_LLM_CLOUD_API_KEY is not set in backend/.env.")
    conversations, info = load(args.set)
    if args.only:
        wanted = {x.strip() for x in args.only.split(",") if x.strip()}
        conversations = [c for c in conversations if c["id"] in wanted]
    info["memory"] = conversation_module is not None
    rows, extra = asyncio.run(run(conversations, args.mode, (max(args.interval, 0.0), max(args.max_requests, 0))))
    summary = summarise(rows)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    name = out / f"{args.mode}-{args.set}{'-' + args.label if args.label else ''}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    name.write_text(json.dumps({"set": info, "mode": args.mode, "summary": summary, **extra, "rows": rows}, indent=2,
                               ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"set": info, "mode": args.mode, **summary, **extra}, indent=2, ensure_ascii=False))
    if not args.summary_only:
        for r in rows:
            if r["verdict"] not in ("correct", "not_asked"):
                print(f"  - {r['conversation']}.{r['turn']} {r['say']!r} -> {r['verdict']} {r['notes']} [{r['intent']}] {r['reply'][:90]!r}")
    print("saved:", name)


if __name__ == "__main__":
    main()
