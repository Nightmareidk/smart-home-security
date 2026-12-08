"""Measures JARVIS's conversation memory (Stage 2.3.7). Not part of the automatic tests.

    python tools/memory_bench.py

It makes the same large FAKE database as tools/history_bench.py (about 345,000 readings, 8 days) in a new temporary
folder outside the project and OneDrive, and deletes it afterwards. No real database, broker, model or network. It measures:

    how long working out a follow-up takes (memory -> a checked request), without reading the house
    whole follow-ups through jarvis.run with memory (rules only), on the large database
    the memory of 200 conversations (the most kept), and making 10,000 conversations
    10 and 50 conversations at once, each asking three follow-ups, with a fire message in the middle
    how many questions of a conversation reach a model (a counting pretend model)

The results go to %LOCALAPPDATA%\\jarvis-data\\memory-bench (outside Git).
"""
import asyncio
import json
import os
import shutil
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app import jarvis  # noqa: E402
from app.config import Settings  # noqa: E402
from app.conversation import MAX_CONVERSATIONS, Context, Conversations  # noqa: E402
from app.db import Database  # noqa: E402
from app.history import make_request  # noqa: E402
from app.hub import Hub  # noqa: E402
from app.intelligence import Intelligence  # noqa: E402
from history_bench import build, free_ram_mb, gpu, process_ram_mb, stat  # noqa: E402

CONVERSATION = ["What was the average temperature today?", "and yesterday?", "what about the last 7 days?", "and the highest?",
                "and humidity?", "what about right now?", "How much moisture is there?", "the soil", "and yesterday?"]
RESOLVE = [  # (what is remembered, the follow-up)
    (Context(history=make_request(metric="temperature", period="today", statistic="average")), "and yesterday?"),
    (Context(history=make_request(metric="humidity", period="yesterday", statistic="average")), "what was the highest?"),
    (Context(history=make_request(metric="soil_moisture", period="today", statistic="average", plant="1")), "what about plant 2?"),
    (Context(read="fan"), "what about the grow light?"),
    (Context(read="temperature"), "and yesterday?"),
    (Context(options=("humidity", "plants")), "the soil"),
    (Context(period_for=make_request(metric="temperature", period="unspecified", statistic="maximum")), "yesterday"),
    (Context(read="fan"), "turn it off"),
]


class Counting:
    """A pretend local model that counts the questions it gets."""

    name, location = "counting", "local"

    def __init__(self):
        self.questions = []
        self.busy = False

    async def choose(self, question, timeout=None):
        self.questions.append(question)
        from app.llm import Choice
        return Choice(intent="unsupported")

    def status(self):
        return {"provider": self.name, "location": "local", "model": "fake", "state": "ready", "problem": None}

    def start_loading(self):
        pass

    async def close(self):
        pass


async def measure(path: Path, now: float) -> dict:
    out: dict = {}
    # 1. working out a follow-up, without reading the house
    times = {}
    for ctx, text in RESOLVE:
        t = jarvis._strip_fillers(jarvis.normalise(text))
        intent = jarvis.interpret(text)
        values = []
        for _ in range(2000):
            started = time.perf_counter()
            jarvis.follow_up(t, intent, ctx)
            values.append(time.perf_counter() - started)
        times[f"{text} (after {ctx.read or ctx.options or (ctx.history or ctx.period_for).statistic})"] = stat(values)
    out["resolve_follow_up_seconds"] = times

    # 2. whole follow-ups on the large database, rules only
    hub = Hub(Settings(_env_file=None, mqtt_enabled=False, db_path=str(path)), Database(str(path)), lambda *a, **k: True, clock=lambda: now)
    hub.mqtt_up()
    for topic, data in (("home/env/bathroom", {"temp_c": 23.0, "humidity": 55, "iaq": 80}), ("home/sensor/fire", {"flame": False, "gas_level": 5}),
                        ("home/plant/soil", {"plants": [{"id": 1, "moisture_pct": 40}, {"id": 2, "moisture_pct": 60}]}),
                        ("home/door/state", {"locked": True})):
        await hub.handle_message(topic, json.dumps(data).encode())
    whole: dict[str, list] = {q: [] for q in CONVERSATION}
    for _ in range(5):
        store = Conversations()
        memory = store.open("new")
        for q in CONVERSATION:
            started = time.perf_counter()
            reply = await jarvis.run(hub, q, None, store.open(memory.id))
            whole[q].append(time.perf_counter() - started)
            assert reply.ok or reply.intent == "ambiguous", (q, reply)
    out["whole_follow_ups_rules_only_345k_readings"] = {f"{k + 1}. {q}": stat(v) for k, (q, v) in enumerate(whole.items())}

    # 3. memory of the conversations
    tracemalloc.start()
    before = tracemalloc.get_traced_memory()[0]
    store = Conversations()
    for k in range(MAX_CONVERSATIONS):
        m = store.open("new")
        m.keep(m.begin()[0], Context(history=make_request(metric="soil_moisture", period="last_7_days", statistic="average", plant=str(k % 16))))
    full = tracemalloc.get_traced_memory()[0] - before
    tracemalloc.stop()
    started = time.perf_counter()
    many = Conversations()
    for _ in range(10_000):
        many.open("new")
    out["memory"] = {"conversations_kept_at_most": MAX_CONVERSATIONS, "bytes_for_200_full_conversations": full,
                     "bytes_per_conversation": round(full / MAX_CONVERSATIONS), "kept_after_10000_new": len(many),
                     "seconds_per_new_conversation": round((time.perf_counter() - started) / 10_000, 7)}

    # 4. many conversations at once, three follow-ups each, and a fire message in the middle
    for count in (10, 50):
        out[f"{count}_conversations_at_once"] = await at_once(hub, count)

    # 5. how often a model is asked in a conversation
    model = Counting()
    brain = Intelligence(Settings(_env_file=None, llm_enabled=True, llm_mode="local"), local=model, cloud=Counting())
    store = Conversations()
    memory = store.open("new")
    for q in CONVERSATION + ["what about it?", "and the other one?", "how balmy is it in there"]:
        await jarvis.run(hub, q, brain, store.open(memory.id))
    out["model_requests"] = {"questions": len(CONVERSATION) + 3, "sent_to_the_model": model.questions}
    return out


METRICS = ("temperature", "humidity", "soil_moisture")


async def at_once(hub, count: int) -> dict:
    lags, stop = [], asyncio.Event()

    async def ticker():
        while not stop.is_set():
            t = time.perf_counter()
            await asyncio.sleep(0.01)
            lags.append(time.perf_counter() - t - 0.01)

    store = Conversations()
    answer_times: list[float] = []

    async def talk(k: int):
        memory = store.open("new")
        first = ("What was the average temperature in the last 7 days?", "What was the lowest humidity yesterday?",
                 "What was the average soil moisture of each plant in the last 3 days?")[k % 3]
        replies = []
        for q in (first, "and the highest?", "and today?"):
            started = time.perf_counter()
            replies.append(await jarvis.run(hub, q, None, store.open(memory.id)))
            answer_times.append(time.perf_counter() - started)
        return k, replies

    tick = asyncio.ensure_future(ticker())
    started = time.perf_counter()
    talks = [asyncio.ensure_future(talk(k)) for k in range(count)]
    await asyncio.sleep(0.02)
    t = time.perf_counter()
    await hub.handle_message("home/sensor/fire", json.dumps({"flame": True, "gas_level": 5}).encode())
    alarm = time.perf_counter() - t
    alarm_first = not all(x.done() for x in talks)
    results = await asyncio.gather(*talks)
    total = time.perf_counter() - started
    stop.set()
    await tick
    await hub.handle_message("home/sensor/fire", json.dumps({"flame": False, "gas_level": 5}).encode())
    replies = [r for _, rs in results for r in rs]
    answered = [(k, r) for k, rs in results for r in rs if r.ok]
    return {
        "answers": len(replies), "answered": len(answered),
        "said_it_took_too_long": sum("took too long" in r.text for r in replies),
        "wrong_metric_in_any_answer": sum(r.history.metric != METRICS[k % 3] for k, r in answered),
        "seconds_total": round(total, 3), "answer_seconds": stat(answer_times), "event_loop_lag": stat(lags),
        "fire_message_seconds": round(alarm, 4), "fire_handled_while_answers_were_running": alarm_first,
        "asked_again_after_a_failed_first_answer": sum(r.intent == "context_missing" for r in replies),
        # every answer from the saved history given after the fire message says the danger first
        "every_later_history_answer_said_the_danger_first": all(r.text.startswith("Danger") for _, rs in results for r in rs[1:] if r.ok),
    }


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    folder = Path(tempfile.mkdtemp(prefix="jarvis-memory-bench-"))
    try:
        now = time.time()
        path = folder / "bench.db"
        rows = build(path, now, heavy=False)
        ram_before = free_ram_mb()
        result = {"readings": rows, "free_ram_before": ram_before, **asyncio.run(measure(path, now)),
                  "process_ram": process_ram_mb(), "free_ram_after": free_ram_mb(), "gpu": gpu()}
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    out = Path(os.environ.get("LOCALAPPDATA", ".")) / "jarvis-data" / "memory-bench"
    out.mkdir(parents=True, exist_ok=True)
    name = out / f"memory-bench-{time.strftime('%Y%m%d-%H%M%S')}.json"
    name.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    print("saved:", name)


if __name__ == "__main__":
    main()
