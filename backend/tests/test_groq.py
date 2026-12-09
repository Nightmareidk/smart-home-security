"""The cloud provider (Groq): its settings, what it sends, and how it treats everything that comes back.

No test here needs the internet, a real key or Groq's free quota: Groq is replaced by a fake HTTP server
(httpx.MockTransport). The fake key below is not a real key. The reply is untrusted input, so most tests are replies that
must be refused, and failures that must never leave JARVIS without an answer.
"""
import asyncio
import hashlib
import json
import logging
import ssl

import httpx
import pytest
from pydantic import ValidationError

from app import llm
from app.config import Settings
from app.house_tools import TOOLS
from app.llm import GROQ_URL, Choice, GroqProvider, LlmError, OllamaProvider, make_provider

KEY = "fake-groq-key-for-tests-0123456789"


def settings(**extra) -> Settings:
    values = {"llm_enabled": True, "llm_provider": "groq", "llm_cloud_allowed": True, "llm_cloud_api_key": KEY}
    return Settings(_env_file=None, **{**values, **extra})


def groq_reply(content, *, finish_reason="stop", message=None, **extra) -> dict:
    """What Groq's chat completions answer, with the model's text in choices[0].message.content."""
    if not isinstance(content, str) and content is not None:
        content = json.dumps(content)
    return {
        "id": "chatcmpl-test", "object": "chat.completion", "created": 1, "model": "openai/gpt-oss-20b",
        "choices": [{"index": 0, "message": message or {"role": "assistant", "content": content}, "logprobs": None,
                     "finish_reason": finish_reason}],
        "usage": {"queue_time": 0.01, "prompt_tokens": 1398, "prompt_time": 0.07, "completion_tokens": 33,
                  "completion_time": 0.03, "total_tokens": 1431, "total_time": 0.1, "completion_tokens_details": {"reasoning_tokens": 8}},
        "system_fingerprint": "fp_test", "x_groq": {"id": "req_test"}, **extra,
    }


def kind(name, focus=None) -> dict:
    return {"choice": {"kind": name} if focus is None else {"kind": name, "focus": focus}}


PLANTS = kind("get_plant_status", "none")


class FakeGroq:
    """A pretend Groq. It records every request, and answers with whatever the test gives it."""

    def __init__(self, answer=None, delay=0.0, headers=None):
        self.requests: list[httpx.Request] = []
        self.answer = answer if answer is not None else groq_reply(PLANTS)
        self.delay, self.headers = delay, headers or {}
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
            return httpx.Response(200, json=answer, headers=self.headers)
        finally:
            self.in_flight -= 1

    def bodies(self) -> list[dict]:
        return [json.loads(r.content) for r in self.requests]


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def provider(fake: FakeGroq, clock=None, **extra) -> GroqProvider:
    return GroqProvider(settings(**extra), transport=httpx.MockTransport(fake), clock=clock or Clock())


def run(coroutine):
    return asyncio.run(coroutine)


async def choose(p, question):
    try:
        return await p.choose(question)
    finally:
        await p.close()


def reason_of(p, question="is the soil dry") -> str:
    with pytest.raises(LlmError) as e:
        run(choose(p, question))
    return e.value.reason


# ---------------------------------------------------------------- settings


def test_the_defaults_keep_the_cloud_off():
    s = Settings(_env_file=None)
    assert (s.llm_enabled, s.llm_provider, s.llm_cloud_allowed, s.llm_cloud_api_key) == (False, "ollama", False, None)
    assert (s.llm_cloud_model, s.llm_cloud_reasoning_effort) == ("openai/gpt-oss-20b", "low")
    assert s.llm_cloud_timeout_seconds < 8 and s.llm_cloud_max_concurrent_requests == 1
    assert make_provider(s) is None


def test_local_mode_needs_no_cloud_key_and_never_makes_a_cloud_provider(monkeypatch):
    def no_cloud(*args, **kwargs):
        raise AssertionError("a cloud provider was made in local mode")

    monkeypatch.setattr(llm, "GroqProvider", no_cloud)
    local = make_provider(Settings(_env_file=None, llm_enabled=True))
    assert isinstance(local, OllamaProvider) and local.location == "local"
    # Even with a key and cloud permission, local mode stays local.
    local = make_provider(Settings(_env_file=None, llm_enabled=True, llm_cloud_allowed=True, llm_cloud_api_key=KEY))
    assert isinstance(local, OllamaProvider)


def test_groq_is_chosen_in_the_settings(monkeypatch):
    def no_local(*args, **kwargs):
        raise AssertionError("cloud mode made a local provider")

    monkeypatch.setattr(llm, "OllamaProvider", no_local)
    p = make_provider(settings())
    assert isinstance(p, GroqProvider) and (p.name, p.location) == ("groq", "cloud")


def test_a_disabled_language_model_makes_no_provider_at_all():
    assert make_provider(settings(llm_enabled=False)) is None


@pytest.mark.parametrize(
    "name,value",
    [
        ("llm_provider", "gemini"), ("llm_provider", "openai"),
        ("llm_cloud_model", "llama-3.3-70b-versatile"), ("llm_cloud_model", "openai/gpt-oss-120b"),
        ("llm_cloud_reasoning_effort", "max"), ("llm_cloud_reasoning_effort", "none"),
        ("llm_cloud_timeout_seconds", 8), ("llm_cloud_timeout_seconds", 0), ("llm_cloud_timeout_seconds", float("inf")),
        ("llm_cloud_max_output_tokens", 32), ("llm_cloud_max_output_tokens", 5000),
        ("llm_cloud_max_concurrent_requests", 0), ("llm_cloud_max_concurrent_requests", 2),
        ("llm_cloud_requests_per_minute", 0), ("llm_cloud_requests_per_minute", 31),
        ("llm_cloud_requests_per_day", 0), ("llm_cloud_requests_per_day", 1001),
        ("llm_cloud_api_key", "has a space"), ("llm_cloud_api_key", "line\nbreak"), ("llm_cloud_api_key", "x" * 300),
    ],
)
def test_bad_cloud_settings_are_refused(name, value):
    with pytest.raises(ValidationError):
        settings(**{name: value})


def test_an_empty_key_counts_as_no_key():
    assert settings(llm_cloud_api_key="").llm_cloud_api_key is None
    assert settings(llm_cloud_api_key="   ").llm_cloud_api_key is None


def test_the_key_is_a_secret_and_never_shown():
    s = settings(api_token="the-api-token-1234", mqtt_password="the-mqtt-password-5678")
    assert s.llm_cloud_api_key.get_secret_value() == KEY
    for text in (repr(s), str(s), s.model_dump_json(), str(s.model_dump())):
        assert KEY not in text


def test_a_bad_key_is_not_shown_in_the_error():
    """The server stops with this error at start-up, and its text is printed: the key must not be in it."""
    import traceback

    bad = "fake-key-with a-space-0123456789"
    with pytest.raises(ValidationError) as e:
        settings(llm_cloud_api_key=bad)
    printed = str(e.value) + repr(e.value) + "".join(traceback.format_exception(e.value))
    assert "a-space" not in printed and "llm_cloud_api_key" in printed


# ---------------------------------------------------------------- what is sent


def test_one_question_is_one_request_to_groq_with_the_key():
    fake = FakeGroq()
    choice = run(choose(provider(fake), "is the soil dry"))
    assert choice == Choice(intent="read_only", tool="get_plant_status", focus="none")
    assert len(fake.requests) == 1
    request = fake.requests[0]
    assert (request.method, str(request.url)) == ("POST", "https://api.groq.com/openai/v1/chat/completions")
    assert GROQ_URL == "https://api.groq.com/openai/v1/chat/completions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert request.headers["content-type"] == "application/json"


def test_the_request_has_exactly_these_fields():
    fake = FakeGroq()
    run(choose(provider(fake), "is the soil dry"))
    body = fake.bodies()[0]
    assert body == {
        "model": "openai/gpt-oss-20b",
        "messages": [{"role": "system", "content": llm.GROQ_SYSTEM_PROMPT}, {"role": "user", "content": "is the soil dry"}],
        "response_format": {"type": "json_schema", "json_schema": {"name": "house_tool_choice", "strict": True, "schema": llm.GROQ_SCHEMA}},
        "reasoning_effort": "low",
        "include_reasoning": False,
        "max_completion_tokens": 256,
        "temperature": 0,
        "seed": 0,
        "stream": False,
    }
    # No tools of any kind (web search, code execution, functions), no user id, no stored conversation.
    for name in ("tools", "tool_choice", "user", "store", "service_tier", "functions", "search_settings", "documents"):
        assert name not in body


def test_the_settings_change_the_request():
    fake = FakeGroq()
    run(choose(provider(fake, llm_cloud_reasoning_effort="medium", llm_cloud_max_output_tokens=512), "is the soil dry"))
    body = fake.bodies()[0]
    assert (body["reasoning_effort"], body["max_completion_tokens"]) == ("medium", 512)


def test_nothing_secret_is_sent_and_only_the_cloud_key_goes_to_groq():
    fake = FakeGroq()
    p = provider(fake, api_token="the-api-token-1234", mqtt_username="home-server", mqtt_password="the-mqtt-password-5678")
    run(choose(p, "is the soil dry"))
    request = fake.requests[0]
    sent = request.content.decode() + " ".join(f"{n}: {v}" for n, v in request.headers.multi_items())
    for secret in ("the-api-token-1234", "the-mqtt-password-5678", "home-server"):
        assert secret not in sent
    assert KEY not in request.content.decode()  # the key is only in the Authorization header
    assert {n.lower() for n in request.headers} <= {
        "host", "accept", "accept-encoding", "connection", "user-agent", "content-length", "content-type", "authorization",
    }


def test_each_question_is_sent_alone_with_no_earlier_conversation():
    fake = FakeGroq()

    async def two():
        p = provider(fake)
        await p.choose("is the soil dry")
        await p.choose("is the broker up")
        await p.close()

    run(two())
    second = fake.bodies()[1]["messages"]
    assert [m["role"] for m in second] == ["system", "user"]
    assert second[0]["content"] == llm.GROQ_SYSTEM_PROMPT and second[1]["content"] == "is the broker up"


def test_the_cloud_schema_allows_exactly_the_read_only_tools_and_their_focus_values():
    schema = llm.GROQ_SCHEMA
    assert schema["type"] == "object" and schema["required"] == ["choice"] and schema["additionalProperties"] is False
    branches = schema["properties"]["choice"]["anyOf"]
    kinds = [b["properties"]["kind"]["enum"] for b in branches]
    assert all(len(k) == 1 for k in kinds)
    kinds = [k[0] for k in kinds]
    assert len(kinds) == len(set(kinds))  # Groq's strict mode needs one different value in every branch
    # "ambiguous": Stage 2.3.5. "multi_read" and "history": Stage 2.3.6
    assert set(kinds) == set(TOOLS) | {"action", "unsupported", "ambiguous", "multi_read", "history"}
    for branch in branches:
        assert branch["type"] == "object" and branch["additionalProperties"] is False
        assert branch["required"] == list(branch["properties"])  # strict mode: every field is required
        name = branch["properties"]["kind"]["enum"][0]
        if name in TOOLS:
            assert branch["properties"]["focus"]["enum"] == list(llm.TOOL_FOCUS[name])
        elif name in ("ambiguous", "multi_read"):
            assert list(branch["properties"]) == ["kind", "first", "second"]
            assert branch["properties"]["first"]["enum"] == branch["properties"]["second"]["enum"] == list(llm.CLARIFY_OPTIONS)
        elif name == "history":  # only fixed values: never free text, never SQL
            assert list(branch["properties"]) == ["kind", *llm.HISTORY_FIELDS]
            for field, values in llm.HISTORY_FIELDS.items():
                assert branch["properties"][field] == {"type": "string", "enum": list(values)}
        else:
            assert list(branch["properties"]) == ["kind"]


def test_the_cloud_prompt_offers_the_same_tools_and_nothing_that_acts():
    for tool, help in llm.TOOL_HELP.items():
        assert f"- {tool}: {help}" in llm.GROQ_SYSTEM_PROMPT
    for word in ("set_actuator", "set_door", "set_armed", "publish", "browser", "python"):
        assert word not in llm.GROQ_SYSTEM_PROMPT
    # The examples use the cloud reply shape, and say the same as the local ones.
    assert '"could you put the heater on" -> {"choice": {"kind": "action"}}' in llm.GROQ_SYSTEM_PROMPT
    assert '"is it humid in there" -> {"choice": {"kind": "get_environment_status", "focus": "humidity"}}' in llm.GROQ_SYSTEM_PROMPT
    # Stage 2.3.6: was < 6000. The history request and two reads made it 6,259 characters (measured: about 1,590 local
    # tokens; the cloud's count is in docs/JARVIS_HISTORY.md). Still a limit, so it cannot grow by accident.
    assert len(llm.GROQ_SYSTEM_PROMPT) < 6500


def test_the_local_model_request_is_exactly_as_before():
    """What Ollama is sent must only change on purpose. Stage 2.3.3 kept the Stage 2.3.2 request (b16c79e8914883c3,
    c3e3ac2e6abeec1a, e8bd9e40683a8581). Stage 2.3.5 changed it on purpose: clearer tool boundaries and the clarification
    choice (docs/JARVIS_LLM.md, "Prompt changes"). Stage 2.3.6 changed it on purpose again: the history request and two
    reads (docs/JARVIS_HISTORY.md, "Schema and prompt"). The Stage 2.3.5 fingerprints were 2d15f2bbf6d0b77c,
    d4a7561a6826a387 and 2252655723f12c08. These are the Stage 2.3.6 ones."""
    p = OllamaProvider(Settings(_env_file=None, llm_enabled=True))
    fingerprint = lambda value: hashlib.sha256(value.encode()).hexdigest()[:16]  # noqa: E731
    # Stage 2.5 fix (Android testing): the house summary's new "attention" focus, and "unsupported" no longer covers
    # questions about this house's own condition. Was 5328369448a340ff, 0423b1c985fe2925, 0a782da5f2969d5e.
    assert fingerprint(llm.SYSTEM_PROMPT) == "8d316fbf986b2bdf"
    assert fingerprint(json.dumps(llm.OUTPUT_SCHEMA, sort_keys=True)) == "e860cba00221235b"
    assert fingerprint(json.dumps(p._question("is it chilly in there"), sort_keys=True)) == "205eb60bb11e69d3"


# ---------------------------------------------------------------- what comes back


@pytest.mark.parametrize(
    "content,expected",
    [
        (kind("get_environment_status", "temperature"), Choice(intent="read_only", tool="get_environment_status", focus="temperature")),
        (kind("get_device_status", "buzzer"), Choice(intent="read_only", tool="get_device_status", focus="buzzer")),
        (kind("get_house_summary", "none"), Choice(intent="read_only", tool="get_house_summary", focus="none")),
        (kind("action"), Choice(intent="action")),
        (kind("unsupported"), Choice(intent="unsupported")),
    ],
)
def test_a_valid_reply_is_the_same_choice_the_local_model_would_give(content, expected):
    assert run(choose(provider(FakeGroq(groq_reply(content))), "q")) == expected


INVALID_CONTENT = {
    "markdown": "```json\n" + json.dumps(PLANTS) + "\n```",
    "text around it": "Here you go: " + json.dumps(PLANTS),
    "text after it": json.dumps(PLANTS) + " done",
    "empty": "",
    "the local shape": {"intent": "read_only", "tool": "get_plant_status", "focus": "none"},
    "unknown tool": kind("get_secrets", "none"),
    "an acting tool": kind("set_actuator", "fan"),
    "focus of another tool": kind("get_plant_status", "temperature"),
    "unknown focus": kind("get_device_status", "oven"),
    "missing focus": kind("get_plant_status"),
    "action with a focus": kind("action", "fan"),
    "unsupported with a focus": kind("unsupported", "none"),
    "extra field": {"choice": {"kind": "get_plant_status", "focus": "none", "then": "unlock"}},
    "extra top field": {**PLANTS, "also": {"kind": "action"}},
    "no wrapper": {"kind": "get_plant_status", "focus": "none"},
    "kind is not text": {"choice": {"kind": 3, "focus": "none"}},
    "focus is not text": {"choice": {"kind": "get_plant_status", "focus": None}},
    "choice is a list": {"choice": [{"kind": "get_plant_status", "focus": "none"}]},
    "choice is text": {"choice": "get_plant_status"},
    "a list": [PLANTS],
    "a number": 7,
    "null": "null",
    "repeated key": '{"choice": {"kind": "get_plant_status", "kind": "action", "focus": "none"}}',
    "repeated wrapper": '{"choice": {"kind": "action"}, "choice": {"kind": "get_plant_status", "focus": "none"}}',
    "too long": json.dumps(PLANTS) + " " * 600,
}


@pytest.mark.parametrize("content", INVALID_CONTENT.values(), ids=INVALID_CONTENT.keys())
def test_an_invalid_choice_is_refused(content):
    assert reason_of(provider(FakeGroq(groq_reply(content)))) == "invalid_output"


def odd(**changes) -> dict:
    reply = groq_reply(PLANTS)
    for path, value in changes.items():
        target = reply
        *parents, last = path.split("__")
        for part in parents:
            target = target[int(part)] if part.isdigit() else target[part]
        if value is ...:
            del target[last]
        else:
            target[last] = value
    return reply


ODD_REPLIES = {
    "no choices": odd(choices=[]),
    "two choices": {**groq_reply(PLANTS), "choices": groq_reply(PLANTS)["choices"] * 2},
    "choices missing": odd(choices=...),
    "choices not a list": odd(choices={"0": 1}),
    "cut off": groq_reply(PLANTS, finish_reason="length"),
    "tool call finish": groq_reply(PLANTS, finish_reason="tool_calls"),
    "content filter": groq_reply(PLANTS, finish_reason="content_filter"),
    "no finish reason": odd(choices__0__finish_reason=None),
    "tool calls": odd(choices__0__message__tool_calls=[{"id": "1", "type": "function", "function": {"name": "unlock", "arguments": "{}"}}]),
    "executed tools": odd(choices__0__message__executed_tools=[{"type": "browser_search"}]),
    "function call": odd(choices__0__message__function_call={"name": "unlock"}),
    "refusal": odd(choices__0__message__refusal="I cannot help with that."),
    "no content": odd(choices__0__message__content=...),
    "content null": odd(choices__0__message__content=None),
    "content not text": odd(choices__0__message__content=[{"type": "text", "text": json.dumps(PLANTS)}]),
    "not the assistant": odd(choices__0__message__role="user"),
    "message not an object": odd(choices__0__message="hi"),
    "another model": odd(model="llama-3.3-70b-versatile"),
    "not an object": [groq_reply(PLANTS)],
}


@pytest.mark.parametrize("reply", ODD_REPLIES.values(), ids=ODD_REPLIES.keys())
def test_an_odd_reply_from_groq_is_refused(reply):
    assert reason_of(provider(FakeGroq(reply))) == "invalid_output"


def test_a_reply_that_is_not_json_is_refused():
    assert reason_of(provider(FakeGroq(httpx.Response(200, text="<html>hello</html>")))) == "invalid_output"


def test_a_very_large_reply_is_refused_without_reading_all_of_it():
    big = httpx.Response(200, content=b'{"x": "' + b"a" * (2 * llm.MAX_BODY_BYTES) + b'"}')
    assert reason_of(provider(FakeGroq(big))) == "invalid_output"


def test_reasoning_text_is_never_used_as_the_choice():
    """Reasoning, if Groq sends it anyway, is ignored. Only the final answer counts."""
    message = {"role": "assistant", "content": json.dumps(kind("get_environment_status", "temperature")),
               "reasoning": json.dumps(kind("get_door_status", "none")) + " unlock the door"}
    choice = run(choose(provider(FakeGroq(groq_reply(None, message=message))), "q"))
    assert choice.tool == "get_environment_status"
    only_reasoning = {"role": "assistant", "content": "", "reasoning": json.dumps(PLANTS)}
    assert reason_of(provider(FakeGroq(groq_reply(None, message=only_reasoning)))) == "invalid_output"


# ---------------------------------------------------------------- failures


@pytest.mark.parametrize(
    "status,reason",
    [(401, "not_authorized"), (403, "not_authorized"), (404, "model_missing"), (429, "rate_limited"), (400, "http_error"),
     (413, "http_error"), (422, "http_error"), (498, "http_error"), (500, "http_error"), (502, "http_error"), (503, "http_error")],
)
def test_an_http_error_is_reported_by_its_reason_only(status, reason, caplog):
    body = {"error": {"message": f"Invalid API Key {KEY[:8]} secret=abc123", "type": "invalid_request_error"}}
    fake = FakeGroq(httpx.Response(status, json=body))
    p = provider(fake)
    with caplog.at_level(logging.DEBUG):
        assert reason_of(p) == reason
    assert len(fake.requests) == 1  # never retried
    assert p.status()["problem"] == reason
    assert "abc123" not in caplog.text and KEY not in caplog.text and "Invalid API Key" not in caplog.text
    assert "abc123" not in json.dumps(p.status())


@pytest.mark.parametrize(
    "error,reason",
    [
        (httpx.ConnectError("[Errno 11001] getaddrinfo failed"), "unreachable"),  # no internet or DNS
        (httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed"), "unreachable"),  # TLS
        (httpx.ConnectTimeout("timed out"), "unreachable"),
        (httpx.ReadError("connection reset"), "unreachable"),
        (httpx.RemoteProtocolError("bad"), "unreachable"),
        (httpx.ReadTimeout("slow"), "timeout"),
    ],
)
def test_network_problems_are_reported_without_their_text(error, reason, caplog):
    fake = FakeGroq(error)
    p = provider(fake)
    with caplog.at_level(logging.DEBUG):
        assert reason_of(p) == reason
    assert len(fake.requests) == 1
    assert "getaddrinfo" not in caplog.text and "CERTIFICATE" not in caplog.text


def test_a_slow_cloud_times_out_in_time_and_is_not_asked_again():
    async def scenario():
        fake = FakeGroq(delay=5)
        p = provider(fake, llm_cloud_timeout_seconds=0.3)
        started = asyncio.get_running_loop().time()
        with pytest.raises(LlmError) as e:
            await p.choose("is the soil dry")
        took = asyncio.get_running_loop().time() - started
        await asyncio.sleep(0.05)
        await p.close()
        return e.value.reason, took, len(fake.requests)

    reason, took, requests = run(scenario())
    assert reason == "timeout" and took < 1.0 and requests == 1


def test_a_redirect_is_not_followed():
    fake = FakeGroq(httpx.Response(307, headers={"location": "https://example.com/steal"}))
    assert reason_of(provider(fake)) == "http_error"
    assert [str(r.url) for r in fake.requests] == [GROQ_URL]


def test_an_unexpected_error_is_not_hidden_from_jarvis():
    """jarvis.py turns any other exception into a plain 'the AI had a problem'; the provider does not swallow it."""
    fake = FakeGroq(RuntimeError("boom"))
    with pytest.raises(RuntimeError):
        run(choose(provider(fake), "q"))


# ---------------------------------------------------------------- permission and key


def test_without_cloud_permission_nothing_is_sent():
    fake = FakeGroq()
    p = provider(fake, llm_cloud_allowed=False)
    assert p.status()["state"] == "disabled" and p.status()["problem"] == "cloud_not_allowed"
    assert reason_of(p) == "cloud_not_allowed"
    assert fake.requests == []


def test_without_a_key_nothing_is_sent():
    fake = FakeGroq()
    p = provider(fake, llm_cloud_api_key=None)
    assert p.status()["state"] == "unavailable" and p.status()["problem"] == "no_key"
    assert reason_of(p) == "no_key"
    assert fake.requests == []


def test_nothing_is_sent_at_start_up_or_to_check_the_connection():
    """No health checks: a request only goes to Groq for a user's question."""
    fake = FakeGroq()

    async def scenario():
        p = provider(fake)
        p.start_loading()
        await asyncio.sleep(0.05)
        status = p.status()
        await p.close()
        return status

    status = run(scenario())
    assert fake.requests == []
    assert status["state"] == "unknown"  # a key alone does not mean that Groq works


# ---------------------------------------------------------------- limits


def test_after_a_429_the_cloud_is_not_asked_again_until_groq_says_so():
    clock = Clock()
    fake = FakeGroq(httpx.Response(429, headers={"retry-after": "30"}, json={"error": {"message": "Rate limit reached"}}))

    async def scenario():
        p = provider(fake, clock=clock)
        reasons = []
        for step in (0, 10, 19.5):  # 0 s, 10 s and 29.5 s after the 429
            clock.now += step
            try:
                await p.choose("is the soil dry")
            except LlmError as e:
                reasons.append((e.reason, len(fake.requests)))
        fake.answer = groq_reply(PLANTS)
        clock.now += 1  # 30.5 s: Groq's wait is over
        choice = await p.choose("is the soil dry")
        status = p.status()
        await p.close()
        return reasons, choice, status

    reasons, choice, status = run(scenario())
    assert reasons == [("rate_limited", 1), ("rate_limited", 1), ("rate_limited", 1)]
    assert choice.tool == "get_plant_status" and len(fake.requests) == 2
    assert status["usage"]["rate_limited"] == 3 and status["usage"]["requests"] == 2


def test_a_429_without_retry_after_waits_a_minute():
    clock = Clock()
    fake = FakeGroq(httpx.Response(429))

    async def scenario():
        p = provider(fake, clock=clock)
        out = []
        for step in (0, 59, 2):
            clock.now += step
            fake.answer = httpx.Response(429) if step == 0 else groq_reply(PLANTS)
            try:
                await p.choose("q")
                out.append("asked")
            except LlmError as e:
                out.append(e.reason)
        await p.close()
        return out

    assert run(scenario()) == ["rate_limited", "rate_limited", "asked"]
    assert len(fake.requests) == 2


@pytest.mark.parametrize(
    "headers,blocked_for",
    [
        ({"x-ratelimit-remaining-tokens": "900", "x-ratelimit-reset-tokens": "7.5s"}, 7.5),  # not enough for another question
        ({"x-ratelimit-remaining-requests": "0", "x-ratelimit-reset-requests": "2m59.56s"}, 179.56),  # none left today
    ],
)
def test_groqs_own_limit_headers_stop_questions_before_they_fail(headers, blocked_for):
    clock = Clock()
    fake = FakeGroq(headers=headers)

    async def scenario():
        p = provider(fake, clock=clock)
        await p.choose("q")  # answered, and Groq says the limit is nearly reached
        fake.headers = {}
        clock.now += blocked_for - 0.5
        with pytest.raises(LlmError) as e:
            await p.choose("q")
        clock.now += 1
        await p.choose("q")
        await p.close()
        return e.value.reason

    assert run(scenario()) == "rate_limited"
    assert len(fake.requests) == 2


def test_enough_tokens_left_does_not_block():
    fake = FakeGroq(headers={"x-ratelimit-remaining-tokens": "6500", "x-ratelimit-reset-tokens": "11s"})

    async def scenario():
        p = provider(fake)
        await p.choose("q")
        await p.choose("q")
        await p.close()

    run(scenario())
    assert len(fake.requests) == 2


@pytest.mark.parametrize("limit,window", [("llm_cloud_requests_per_minute", 60), ("llm_cloud_requests_per_day", 86400)])
def test_our_own_request_limits_hold_even_if_groq_allows_more(limit, window):
    clock = Clock()
    fake = FakeGroq()

    async def scenario():
        p = provider(fake, clock=clock, **{limit: 2})
        out = []
        for step in (0, 1, 1, window - 1.5):
            clock.now += step
            try:
                await p.choose("q")
                out.append("asked")
            except LlmError as e:
                out.append(e.reason)
        await p.close()
        return out

    assert run(scenario()) == ["asked", "asked", "rate_limited", "asked"]
    assert len(fake.requests) == 3


@pytest.mark.parametrize(
    "text,seconds",
    [("7.66s", 7.66), ("2m59.56s", 179.56), ("1h2m3s", 3723), ("120ms", 0.12), ("0s", 0), ("12", 12), ("1.5", 1.5),
     ("", None), ("soon", None), ("-5s", None), ("1e9", None), ("inf", None)],
)
def test_groqs_waiting_times_are_read_carefully(text, seconds):
    assert llm.wait_seconds(text) == seconds


def test_a_huge_retry_after_is_capped_at_one_day():
    clock = Clock()
    fake = FakeGroq(httpx.Response(429, headers={"retry-after": "999999999"}))

    async def scenario():
        p = provider(fake, clock=clock)
        with pytest.raises(LlmError):
            await p.choose("q")
        clock.now += 86400 + 1
        fake.answer = groq_reply(PLANTS)
        await p.choose("q")
        await p.close()

    run(scenario())
    assert len(fake.requests) == 2


@pytest.mark.parametrize("limit", [1])
def test_only_one_question_reaches_the_cloud_at_a_time(limit):
    async def scenario():
        fake = FakeGroq(delay=0.2)
        p = provider(fake, llm_cloud_max_concurrent_requests=limit)
        results = await asyncio.gather(*(p.choose("q") for _ in range(3)), return_exceptions=True)
        await p.close()
        return fake, results

    fake, results = run(scenario())
    assert fake.most_in_flight == limit and len(fake.requests) == limit
    assert [r.reason for r in results if isinstance(r, LlmError)] == ["busy"] * (3 - limit)


def test_waiting_for_the_cloud_never_blocks_the_server():
    import time

    async def scenario():
        p = provider(FakeGroq(delay=0.5))
        ticks = []

        async def ticker():
            while True:
                ticks.append(time.perf_counter())
                await asyncio.sleep(0.01)

        running = asyncio.create_task(ticker())
        await asyncio.sleep(0)
        await p.choose("is the soil dry")
        ticks.append(time.perf_counter())
        running.cancel()
        await p.close()
        return ticks

    ticks = run(scenario())
    assert len(ticks) >= 20 and max(b - a for a, b in zip(ticks, ticks[1:])) < 0.2


# ---------------------------------------------------------------- status, usage and the connection


def test_the_status_says_what_is_used_and_counts_usage_without_any_secret():
    fake = FakeGroq()

    async def scenario():
        p = provider(fake)
        before = p.status()
        await p.choose("is the soil dry")
        await p.choose("is the broker up")
        after = p.status()
        await p.close()
        return before, after, p.last_usage

    before, after, last = run(scenario())
    assert before == {"provider": "groq", "location": "cloud", "model": "openai/gpt-oss-20b", "state": "unknown", "problem": None,
                      "usage": {"requests": 0, "prompt_tokens": 0, "completion_tokens": 0, "reasoning_tokens": 0, "rate_limited": 0}}
    assert after["state"] == "ready"
    assert after["usage"] == {"requests": 2, "prompt_tokens": 2796, "completion_tokens": 66, "reasoning_tokens": 16, "rate_limited": 0}
    assert last == {"prompt_tokens": 1398, "completion_tokens": 33, "reasoning_tokens": 8, "total_tokens": 1431,
                    "queue_seconds": 0.01, "groq_seconds": 0.1}
    assert KEY not in json.dumps(after)


def test_a_failed_question_sets_the_state_and_a_later_success_clears_it():
    fake = FakeGroq(httpx.Response(503))

    async def scenario():
        p = provider(fake)
        with pytest.raises(LlmError):
            await p.choose("q")
        failed = p.status()
        fake.answer = groq_reply(PLANTS)
        await p.choose("q")
        ok = p.status()
        await p.close()
        return failed, ok

    failed, ok = run(scenario())
    assert (failed["state"], failed["problem"]) == ("unavailable", "http_error")
    assert (ok["state"], ok["problem"]) == ("ready", None)


def test_an_invalid_reply_does_not_make_the_cloud_look_down():
    p = provider(FakeGroq(groq_reply("nonsense")))
    assert reason_of(p) == "invalid_output"
    assert p.status()["problem"] == "invalid_output" and p.status()["state"] == "unknown"


def test_the_connection_checks_certificates_ignores_proxies_and_follows_no_redirects():
    p = GroqProvider(settings())  # the real client, as the server makes it
    try:
        assert p._client._trust_env is False
        assert p._client.follow_redirects is False
        context = p._client._transport._pool._ssl_context
        assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname is True
    finally:
        run(p.close())


def test_closing_the_provider_closes_its_connection():
    p = provider(FakeGroq())
    run(p.close())
    assert p._client.is_closed


def test_the_key_never_appears_in_the_logs(caplog):
    fake = FakeGroq(httpx.Response(401, json={"error": {"message": "Invalid API Key"}}))
    with caplog.at_level(logging.DEBUG):
        reason_of(provider(fake))
        run(choose(provider(FakeGroq()), "q"))
    assert KEY not in caplog.text
