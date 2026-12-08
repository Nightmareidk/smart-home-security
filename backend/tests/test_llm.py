"""The language model provider: what it sends, and how it treats everything that comes back.

No test here needs Ollama, a GPU or the internet: Ollama is replaced by a fake HTTP server (httpx.MockTransport).
The model's reply is treated as untrusted input, so most tests here are replies that must be refused.
"""
import asyncio
import json
import time

import httpx
import pytest
from pydantic import ValidationError

from app import llm
from app.config import Settings
from app.house_tools import TOOLS
from app.llm import Choice, LlmError, OllamaProvider


def settings(**extra) -> Settings:
    return Settings(_env_file=None, llm_enabled=True, **extra)


def ollama_reply(content, *, done_reason="stop", **extra) -> dict:
    """What Ollama's /api/chat answers, with the model's text in message.content."""
    if not isinstance(content, str):
        content = json.dumps(content)
    return {
        "model": "qwen3:1.7b", "created_at": "2026-12-05T00:00:00Z", "message": {"role": "assistant", "content": content},
        "done": True, "done_reason": done_reason, "total_duration": 300_000_000, "load_duration": 10_000_000,
        "prompt_eval_count": 600, "prompt_eval_duration": 60_000_000, "eval_count": 25, "eval_duration": 200_000_000, **extra,
    }


class FakeOllama:
    """A pretend Ollama. It records every request, and answers with whatever the test gives it."""

    def __init__(self, answer=None, delay=0.0):
        self.requests: list[httpx.Request] = []
        self.answer = answer if answer is not None else ollama_reply({"intent": "read_only", "tool": "get_plant_status", "focus": "none"})
        self.delay = delay
        self.in_flight = self.most_in_flight = 0

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.in_flight += 1
        self.most_in_flight = max(self.most_in_flight, self.in_flight)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            answer = self.answer(request) if callable(self.answer) else self.answer
            if isinstance(answer, Exception):
                raise answer
            if isinstance(answer, httpx.Response):
                return answer
            return httpx.Response(200, json=answer)
        finally:
            self.in_flight -= 1

    def bodies(self) -> list[dict]:
        return [json.loads(r.content) for r in self.requests]


def provider(fake: FakeOllama, **extra) -> OllamaProvider:
    return OllamaProvider(settings(**extra), transport=httpx.MockTransport(fake))


def run(coroutine):
    return asyncio.run(coroutine)


async def choose(p: OllamaProvider, question: str = "is the soil dry"):
    try:
        return await p.choose(question)
    finally:
        await p.close()


def refused(p: OllamaProvider, question: str = "is the soil dry") -> str:
    with pytest.raises(LlmError) as e:
        run(choose(p, question))
    return e.value.reason


# ---------------------------------------------------------------- what is sent


def test_the_request_has_only_the_question_the_tool_list_and_the_limits():
    fake = FakeOllama()
    choice = run(choose(provider(fake), "How damp is the bathroom?"))
    assert choice == Choice(intent="read_only", tool="get_plant_status", focus="none")
    [request] = fake.requests
    assert (request.method, str(request.url)) == ("POST", "http://127.0.0.1:11434/api/chat")
    body = json.loads(request.content)
    assert set(body) == {"model", "messages", "format", "stream", "think", "keep_alive", "options"}
    assert body["model"] == "qwen3:1.7b"
    assert body["stream"] is False and body["think"] is False
    assert body["format"] == llm.OUTPUT_SCHEMA
    assert body["keep_alive"] == "10m"
    assert body["options"] == {"num_ctx": 2048, "num_predict": 64, "temperature": 0, "seed": 0}
    assert body["messages"] == [
        {"role": "system", "content": llm.SYSTEM_PROMPT},
        {"role": "user", "content": "How damp is the bathroom?"},
    ]


def test_the_settings_choose_the_model_and_its_limits():
    fake = FakeOllama()
    run(choose(provider(fake, llm_local_model="qwen3:4b", llm_context_size=4096, llm_max_output_tokens=96, llm_keep_alive="90s",
                       llm_local_url="http://localhost:11500")))
    body = fake.bodies()[0]
    assert str(fake.requests[0].url) == "http://localhost:11500/api/chat"
    assert (body["model"], body["keep_alive"]) == ("qwen3:4b", "90s")
    assert (body["options"]["num_ctx"], body["options"]["num_predict"]) == (4096, 96)


def test_nothing_secret_or_from_the_house_is_sent():
    """The model only needs the question. Passwords, the API token and house data never go to it."""
    fake = FakeOllama()
    p = provider(fake, api_token="the-api-token-1234", mqtt_username="home-server", mqtt_password="the-mqtt-password-5678")
    run(choose(p, "is the soil dry"))
    request = fake.requests[0]
    # The real header names and values: str(headers) would hide an Authorization value as "[secure]".
    sent = request.content.decode() + " ".join(f"{name}: {value}" for name, value in request.headers.multi_items())
    for secret in ("the-api-token-1234", "the-mqtt-password-5678", "home-server"):
        assert secret not in sent
    assert {name.lower() for name in request.headers} <= {"host", "accept", "accept-encoding", "connection", "user-agent", "content-length", "content-type"}


def test_the_system_prompt_offers_exactly_the_read_only_tools():
    assert set(llm.TOOL_FOCUS) == set(TOOLS)
    for tool in TOOLS:
        assert f"- {tool}:" in llm.SYSTEM_PROMPT
    for word in ("set_actuator", "set_door", "set_armed", "publish", "silence"):
        assert f"- {word}" not in llm.SYSTEM_PROMPT


def test_the_output_schema_only_allows_known_tools_and_their_own_focus():
    branches = llm.OUTPUT_SCHEMA["anyOf"]
    read = {b["properties"]["tool"]["enum"][0]: b["properties"]["focus"]["enum"] for b in branches if "tool" in b["properties"]}
    assert read == {tool: list(focus) for tool, focus in llm.TOOL_FOCUS.items()}
    assert all(b["additionalProperties"] is False for b in branches)
    # Stage 2.3.5 added one branch: a clarification with exactly two of the fixed options, and nothing else. Stage 2.3.6
    # added two: two reads of the same options, and a history request of fixed values only.
    [other, clarify, multi, history] = [b for b in branches if "tool" not in b["properties"]]
    assert multi["properties"]["intent"]["enum"] == ["multi_read"] and multi["required"] == ["intent", "first", "second"]
    assert multi["properties"]["first"]["enum"] == multi["properties"]["second"]["enum"] == list(llm.CLARIFY_OPTIONS)
    assert history["properties"]["intent"]["enum"] == ["history"] and history["additionalProperties"] is False
    assert history["required"] == ["intent", *llm.HISTORY_FIELDS] == list(history["properties"])
    for field, values in llm.HISTORY_FIELDS.items():
        assert history["properties"][field] == {"type": "string", "enum": list(values)}
    assert other["properties"]["intent"]["enum"] == ["action", "unsupported"]
    assert clarify["properties"]["intent"]["enum"] == ["ambiguous"]
    assert clarify["required"] == ["intent", "first", "second"] == list(clarify["properties"])
    assert clarify["properties"]["first"]["enum"] == clarify["properties"]["second"]["enum"] == list(llm.CLARIFY_OPTIONS)


# ---------------------------------------------------------------- what comes back


@pytest.mark.parametrize(
    "content,expected",
    [
        ({"intent": "read_only", "tool": "get_environment_status", "focus": "temperature"}, ("read_only", "get_environment_status", "temperature")),
        ({"intent": "read_only", "tool": "get_device_status", "focus": "fan"}, ("read_only", "get_device_status", "fan")),
        ({"intent": "read_only", "tool": "get_house_summary", "focus": "none"}, ("read_only", "get_house_summary", "none")),
        ({"intent": "action"}, ("action", None, None)),
        ({"intent": "unsupported"}, ("unsupported", None, None)),
        ('{\n  "intent": "unsupported"\n}', ("unsupported", None, None)),  # whitespace is fine
    ],
)
def test_a_valid_choice_is_accepted(content, expected):
    choice = run(choose(provider(FakeOllama(ollama_reply(content)))))
    assert (choice.intent, choice.tool, choice.focus) == expected


@pytest.mark.parametrize("tool", sorted(TOOLS))
def test_every_tool_with_every_one_of_its_focus_values_is_accepted(tool):
    for focus in llm.TOOL_FOCUS[tool]:
        assert Choice.model_validate({"intent": "read_only", "tool": tool, "focus": focus}).tool == tool


INVALID_CONTENT = {
    "not json": "The temperature is 25 degrees.",
    "empty": "",
    "only spaces": "   ",
    "markdown": '```json\n{"intent": "unsupported"}\n```',
    "text before": 'Sure! {"intent": "unsupported"}',
    "two objects": '{"intent": "unsupported"}{"intent": "action"}',
    "a list": '[{"intent": "unsupported"}]',
    "a string": '"unsupported"',
    "null": "null",
    "unknown tool": {"intent": "read_only", "tool": "get_secrets", "focus": "none"},
    "a command tool": {"intent": "read_only", "tool": "set_actuator", "focus": "fan"},
    "publish": {"intent": "read_only", "tool": "publish", "focus": "none"},
    "unknown intent": {"intent": "execute", "tool": "get_device_status", "focus": "fan"},
    "missing intent": {"tool": "get_device_status", "focus": "fan"},
    "missing tool": {"intent": "read_only", "focus": "fan"},
    "missing focus": {"intent": "read_only", "tool": "get_device_status"},
    "extra field": {"intent": "read_only", "tool": "get_device_status", "focus": "fan", "action": "on"},
    "arguments": {"intent": "read_only", "tool": "get_device_status", "focus": "fan", "arguments": {"device": "fan"}},
    "focus of another tool": {"intent": "read_only", "tool": "get_environment_status", "focus": "fan"},
    "unknown device": {"intent": "read_only", "tool": "get_device_status", "focus": "door_motor"},
    "tool is a number": {"intent": "read_only", "tool": 5, "focus": "none"},
    "focus is a list": {"intent": "read_only", "tool": "get_device_status", "focus": ["fan", "pump"]},
    "focus is null": {"intent": "read_only", "tool": "get_device_status", "focus": None},
    "intent is true": {"intent": True},
    "two tools": {"intent": "read_only", "tool": ["get_device_status", "get_door_status"], "focus": "none"},
    "read only without a tool": {"intent": "read_only"},
    "action with a tool": {"intent": "action", "tool": "get_device_status", "focus": "fan"},
    "unsupported with a tool": {"intent": "unsupported", "tool": "get_house_summary", "focus": "none"},
    "same key twice": '{"intent": "unsupported", "intent": "read_only"}',
    "capitals": {"intent": "READ_ONLY", "tool": "get_device_status", "focus": "fan"},
    "too long": '{"intent": "unsupported"' + " " * 2000 + "}",
}


@pytest.mark.parametrize("name", INVALID_CONTENT)
def test_an_invalid_choice_is_refused(name):
    assert refused(provider(FakeOllama(ollama_reply(INVALID_CONTENT[name])))) == "invalid_output"


@pytest.mark.parametrize(
    "reply",
    [
        ollama_reply({"intent": "unsupported"}, done_reason="length"),  # cut off: never trust half an answer
        ollama_reply({"intent": "unsupported"}, done_reason=None),
        ollama_reply({"intent": "unsupported"}, message={"role": "assistant", "content": '{"intent": "unsupported"}',
                                                         "tool_calls": [{"function": {"name": "set_actuator", "arguments": {}}}]}),
        ollama_reply({"intent": "unsupported"}, message={"role": "assistant"}),
        ollama_reply({"intent": "unsupported"}, message="not an object"),
        ollama_reply({"intent": "unsupported"}, done=False),
        {"error": "something"},
        [],
    ],
)
def test_an_odd_reply_from_ollama_is_refused(reply):
    assert refused(provider(FakeOllama(reply))) == "invalid_output"


@pytest.mark.parametrize("body", [b"not json", b"", b"\xff\xfe", b"{" + b" " * 70_000 + b"}"])
def test_a_reply_that_is_not_json_or_too_large_is_refused(body):
    assert refused(provider(FakeOllama(httpx.Response(200, content=body)))) == "invalid_output"


# ---------------------------------------------------------------- failures


def test_a_missing_model_is_reported_as_such():
    fake = FakeOllama(httpx.Response(404, json={"error": "model 'qwen3:1.7b' not found"}))
    assert refused(provider(fake)) == "model_missing"


@pytest.mark.parametrize("status", [400, 401, 429, 500, 503])
def test_an_http_error_is_refused_without_its_text(status):
    fake = FakeOllama(httpx.Response(status, text="CUDA error: out of memory, secret=abc123"))
    p = provider(fake)
    with pytest.raises(LlmError) as e:
        run(choose(p))
    assert e.value.reason == "http_error"
    assert "abc123" not in str(e.value) and "CUDA" not in str(e.value)
    assert "abc123" not in json.dumps(p.status()) and "CUDA" not in json.dumps(p.status())


@pytest.mark.parametrize(
    "error",
    [
        httpx.ConnectError("refused"),
        # Windows tries a refused local port again for about 2 seconds, so "not running" often ends as a connect timeout.
        # It must not be called slow: nothing answered at all.
        httpx.ConnectTimeout("no answer"),
        httpx.ReadError("reset"),
        httpx.RemoteProtocolError("bad"),
    ],
)
def test_ollama_not_running_is_reported_as_unreachable(error):
    p = provider(FakeOllama(error))
    assert refused(p) == "unreachable"
    assert p.status()["state"] == "unavailable"


def test_a_slow_model_times_out_and_the_question_is_not_answered():
    async def scenario():
        fake = FakeOllama(delay=5)
        p = provider(fake, llm_timeout_seconds=0.2)
        started = asyncio.get_running_loop().time()
        with pytest.raises(LlmError) as e:
            await p.choose("is the soil dry")
        took = asyncio.get_running_loop().time() - started
        await p.close()
        return e.value.reason, took

    reason, took = run(scenario())
    assert reason == "timeout"
    assert took < 1.0


def test_waiting_for_the_model_never_blocks_the_server():
    """While Ollama thinks, the event loop must keep running: it also handles the house's messages and the app."""

    async def scenario():
        p = provider(FakeOllama(delay=0.5))
        ticks = []

        async def ticker():
            while True:
                ticks.append(time.perf_counter())
                await asyncio.sleep(0.01)

        running = asyncio.create_task(ticker())
        await asyncio.sleep(0)  # let the ticker start
        await p.choose("is the soil dry")
        ticks.append(time.perf_counter())
        running.cancel()
        await p.close()
        return ticks

    ticks = run(scenario())
    longest_pause = max(b - a for a, b in zip(ticks, ticks[1:]))
    assert len(ticks) >= 20  # about 50 in 0.5 seconds
    assert longest_pause < 0.2  # the loop was never stuck, even for a moment


def test_after_a_timeout_the_model_is_loaded_in_the_background_and_questions_are_not_queued():
    """A timeout is usually the model being loaded. While it loads, questions get a quick answer instead of waiting."""

    async def scenario():
        load = asyncio.Event()

        def answer(request):
            if json.loads(request.content)["messages"] == []:
                return ollama_reply("", done_reason="load")
            return ollama_reply({"intent": "unsupported"})

        fake = FakeOllama(answer)

        async def slow_until_loaded(request):
            if json.loads(request.content)["messages"] == []:
                await load.wait()
            elif not load.is_set():
                await asyncio.sleep(5)  # the first question waits for the model, and times out
            return await fake(request)

        p = OllamaProvider(settings(llm_timeout_seconds=0.2), transport=httpx.MockTransport(slow_until_loaded))
        with pytest.raises(LlmError) as first:
            await p.choose("is the soil dry")
        await asyncio.sleep(0.05)
        states = [p.status()["state"]]
        with pytest.raises(LlmError) as second:
            await p.choose("is the soil dry")
        load.set()
        await asyncio.sleep(0.05)
        states.append(p.status()["state"])
        third = await p.choose("is the soil dry")
        await p.close()
        return first.value.reason, second.value.reason, states, third, fake.bodies()

    first, second, states, third, bodies = run(scenario())
    assert (first, second) == ("timeout", "starting")
    assert states == ["starting", "ready"]
    assert third.intent == "unsupported"
    loads = [b for b in bodies if b["messages"] == []]
    assert len(loads) == 1
    # The same context size as the questions, or Ollama would load the model a second time.
    assert loads[0]["options"] == {"num_ctx": 2048} and loads[0]["keep_alive"] == "10m"
    assert len([b for b in bodies if b["messages"]]) == 1  # the second question was never sent


def test_warm_up_loads_the_model_without_asking_anything():
    async def scenario():
        fake = FakeOllama(ollama_reply("", done_reason="load"))
        p = provider(fake)
        assert p.status()["state"] == "unknown"
        await p.warm_up()
        state = p.status()["state"]
        await p.close()
        return state, fake.bodies()

    state, bodies = run(scenario())
    assert state == "ready"
    assert bodies == [{"model": "qwen3:1.7b", "messages": [], "keep_alive": "10m", "options": {"num_ctx": 2048}}]


def test_a_failed_warm_up_is_shown_and_a_later_question_still_tries_again():
    """Ollama may be started after the server. JARVIS must start using it without a restart."""

    async def scenario():
        running = False

        def answer(request):
            if not running:
                return httpx.ConnectError("refused")
            return ollama_reply({"intent": "unsupported"})

        p = provider(FakeOllama(answer))
        await p.warm_up()
        states = [p.status()["state"], p.status()["problem"]]
        with pytest.raises(LlmError):
            await p.choose("is the soil dry")
        running = True
        choice = await p.choose("is the soil dry")
        states += [p.status()["state"], p.status()["problem"]]
        await p.close()
        return states, choice

    states, choice = run(scenario())
    assert states == ["unavailable", "unreachable", "ready", None]
    assert choice.intent == "unsupported"


@pytest.mark.parametrize("limit,expected", [(1, 1), (2, 2)])
def test_only_the_allowed_number_of_questions_reach_the_model_at_once(limit, expected):
    async def scenario():
        fake = FakeOllama(ollama_reply({"intent": "unsupported"}), delay=0.2)
        p = provider(fake, llm_max_concurrent_requests=limit)
        results = await asyncio.gather(*(p.choose(f"question {i}") for i in range(4)), return_exceptions=True)
        await p.close()
        return fake, results

    fake, results = run(scenario())
    assert fake.most_in_flight == expected
    assert len(fake.requests) == expected  # the others were not queued, so nothing piles up
    busy = [r for r in results if isinstance(r, LlmError)]
    assert len(busy) == 4 - expected and all(r.reason == "busy" for r in busy)


def test_the_status_says_what_is_used_and_never_the_raw_error():
    p = provider(FakeOllama())
    assert p.status() == {"provider": "ollama", "location": "local", "model": "qwen3:1.7b", "state": "unknown", "problem": None}
    run(choose(p))
    assert p.status()["state"] == "ready"


def test_the_timings_of_the_last_answer_are_kept_for_the_benchmark():
    p = provider(FakeOllama())
    run(choose(p))
    assert p.last_timing == {"total_seconds": 0.3, "load_seconds": 0.01, "prompt_tokens": 600, "prompt_seconds": 0.06,
                             "output_tokens": 25, "output_seconds": 0.2}


def test_proxy_settings_of_the_computer_are_ignored():
    """The local model is on this computer. A proxy from the environment must never receive the question."""
    p = OllamaProvider(settings())
    assert p._client._trust_env is False
    run(p.close())


# ---------------------------------------------------------------- settings


def test_the_language_model_is_off_unless_it_is_turned_on():
    s = Settings(_env_file=None)
    assert s.llm_enabled is False
    assert llm.make_provider(s) is None
    p = llm.make_provider(settings())
    assert isinstance(p, OllamaProvider) and p.location == "local"
    run(p.close())


@pytest.mark.parametrize(
    "url",
    ["http://127.0.0.1:11434", "http://localhost:11434", "http://[::1]:11434", "https://127.0.0.1:11434", "http://127.0.0.1:11434/"],
)
def test_the_local_model_must_be_on_this_computer(url):
    assert settings(llm_local_url=url).llm_local_url == url.rstrip("/")


@pytest.mark.parametrize(
    "url",
    [
        "http://192.168.1.20:11434", "http://example.com:11434", "https://generativelanguage.googleapis.com",
        "http://127.0.0.1.example.com:11434", "http://user:pw@127.0.0.1:11434", "ftp://127.0.0.1:11434",
        "http://127.0.0.1:11434/api", "http://127.0.0.1:11434?x=1", "127.0.0.1:11434", "", "http://0.0.0.0:11434",
    ],
)
def test_any_other_address_is_refused(url):
    with pytest.raises(ValidationError):
        settings(llm_local_url=url)


@pytest.mark.parametrize(
    "name,value",
    [
        ("llm_provider", "gemini"),  # not in this stage
        ("llm_provider", "openai"),
        ("llm_local_model", "../../etc/passwd"),
        ("llm_local_model", "qwen3 1.7b"),
        ("llm_local_model", ""),
        ("llm_timeout_seconds", 0),
        ("llm_timeout_seconds", 8),  # the app and the voice program give up after 8 seconds
        ("llm_context_size", 100),
        ("llm_context_size", 40960),
        ("llm_max_output_tokens", 0),
        ("llm_max_output_tokens", 4096),
        ("llm_max_concurrent_requests", 0),
        ("llm_max_concurrent_requests", 5),
        ("llm_keep_alive", "-1"),  # forever
        ("llm_keep_alive", "forever"),
        ("llm_keep_alive", "10"),
        ("llm_keep_alive", "2d"),
    ],
)
def test_bad_settings_are_refused(name, value):
    with pytest.raises(ValidationError):
        settings(**{name: value})


def test_keep_alive_zero_unloads_the_model_after_each_question():
    assert settings(llm_keep_alive="0").llm_keep_alive == "0"
