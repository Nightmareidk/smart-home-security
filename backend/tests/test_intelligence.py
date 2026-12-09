"""JARVIS's intelligence modes (intelligence.py): which model a question may reach, in what order, and within what time.

The models here are fakes, or the real providers with a pretend HTTP server, so no test needs Ollama, a GPU, the
internet, a key or the free cloud quota. A fake clock stands in for time where a test is about the deadline.
"""
import asyncio
import json
import os

os.environ["HOME_MQTT_ENABLED"] = "false"
os.environ["HOME_DB_PATH"] = ":memory:"
os.environ["HOME_API_TOKEN"] = "test-token"
os.environ["HOME_MOLD_HOLD_SECONDS"] = "0"  # the same as test_api.py, which may run after this file

import httpx  # noqa: E402
import pytest  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from app import intelligence as intel  # noqa: E402
from app.config import Settings  # noqa: E402
from app.db import Database  # noqa: E402
from app.intelligence import FALLBACK_REASONS, MODE_KEY, MODES, Intelligence, ModeNotSaved, ModeRefused, make_intelligence  # noqa: E402
from app.llm import Choice, GroqProvider, LlmError, OllamaProvider  # noqa: E402
from test_groq import KEY, Clock, FakeGroq, groq_reply, kind  # noqa: E402

TEMPERATURE = Choice(intent="read_only", tool="get_environment_status", focus="temperature")
SUMMARY = Choice(intent="read_only", tool="get_house_summary", focus="none")


def settings(**extra) -> Settings:
    """Everything allowed: both models, the cloud, automatic fallback and a key. Tests take away what they test."""
    values = {"llm_enabled": True, "llm_cloud_allowed": True, "llm_cloud_api_key": KEY, "llm_auto_cloud_fallback_allowed": True}
    return Settings(_env_file=None, **{**values, **extra})


class Fake:
    """A provider that answers with the test's choice or problem. `takes` moves the fake clock instead of waiting."""

    def __init__(self, name, location, choice=TEMPERATURE, error=None, state="ready", problem=None, clock=None, takes=0.0,
                 wait: asyncio.Event | None = None, ignore_timeout=False, raises=None):
        self.name, self.location = name, location
        self.choice, self.error, self.clock, self.takes, self.wait = choice, error, clock, takes, wait
        self.state, self.problem, self.ignore_timeout, self.raises = state, problem, ignore_timeout, raises
        self.questions: list[str] = []
        self.timeouts: list[float | None] = []
        self.loads = self.asking = 0
        self.closed = False
        self.log: list | None = None  # shared between two fakes, to see the order of work

    @property
    def busy(self) -> bool:
        return self.asking >= 1

    async def choose(self, question, timeout=None):
        if self.state == "starting":
            raise LlmError("starting")
        if self.busy:
            raise LlmError("busy")
        self.questions.append(question)
        self.timeouts.append(timeout)
        self.asking += 1
        if self.log is not None:
            self.log.append(("start", self.location))
        try:
            if self.wait:
                await self.wait.wait()
            if self.ignore_timeout:
                await asyncio.sleep(30)
            if self.clock is not None and self.takes:
                if timeout is not None and self.takes > timeout:
                    self.clock.now += timeout
                    raise LlmError("timeout")
                self.clock.now += self.takes
            if self.raises:
                raise self.raises
            if self.error:
                raise LlmError(self.error)
            return self.choice
        finally:
            self.asking -= 1
            if self.log is not None:
                self.log.append(("end", self.location))

    def status(self):
        return {"provider": self.name, "location": self.location, "model": "fake", "state": self.state, "problem": self.problem}

    def start_loading(self):
        self.loads += 1
        self.state, self.problem = "starting", None

    async def close(self):
        self.closed = True


def local(**kw) -> Fake:
    return Fake("fake-local", "local", **kw)


def cloud(**kw) -> Fake:
    return Fake("fake-cloud", "cloud", **kw)


def brain(mode="auto", lo=None, cl=None, clock=None, **extra) -> Intelligence:
    i = Intelligence(settings(llm_mode=mode, **extra), local=lo or local(), cloud=cl or cloud(), clock=clock or Clock())
    return i


async def until(done, seconds=3.0):
    """Waits for something a test needs to happen. A bug then makes the test fail, never hang."""
    end = asyncio.get_running_loop().time() + seconds
    while not done():
        assert asyncio.get_running_loop().time() < end, "it never happened"
        await asyncio.sleep(0.001)


@pytest.fixture(scope="module")
def loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture()
def run(loop):
    return loop.run_until_complete


# ---------------------------------------------------------------- A. configuration


@pytest.mark.parametrize(
    ("enabled", "mode", "provider", "expected"),
    [
        (False, None, "ollama", "rules"), (False, "cloud", "groq", "rules"), (False, "auto", "ollama", "rules"),
        (True, None, "ollama", "smart"), (True, None, "groq", "cloud"),  # Stage 2.5: smart is the default (was local)
        (True, "auto", "groq", "auto"), (True, "rules", "groq", "rules"), (True, "local", "groq", "local"), (True, "cloud", "ollama", "cloud"),
    ],
)
def test_the_master_switch_comes_first_then_the_mode_then_the_older_provider_setting(enabled, mode, provider, expected):
    s = Settings(_env_file=None, llm_enabled=enabled, llm_mode=mode, llm_provider=provider)
    assert s.configured_mode() == expected


def test_the_defaults_keep_everything_off_and_inside_the_8_second_limit():
    s = Settings(_env_file=None)
    assert (s.llm_enabled, s.llm_mode, s.llm_cloud_allowed, s.llm_auto_cloud_fallback_allowed) == (False, None, False, False)
    assert s.configured_mode() == "rules" and make_intelligence(s) is None
    assert s.llm_request_budget_seconds == 6.0 and s.llm_auto_local_seconds == 2.5 and s.llm_auto_min_cloud_seconds == 2.0
    # Stage 2.5: smart routing is the default when the models are turned on (it was local).
    assert Settings(_env_file=None, llm_enabled=True).configured_mode() == "smart"


@pytest.mark.parametrize("bad", ["clever", "LOCAL", "cloud-first", "both", "1"])  # "smart" is a mode since Stage 2.5
def test_an_unknown_mode_in_the_settings_is_refused(bad):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, llm_mode=bad)


def test_an_empty_mode_in_the_settings_means_not_set(monkeypatch):
    monkeypatch.setenv("HOME_LLM_MODE", "  ")
    monkeypatch.setenv("HOME_LLM_ENABLED", "true")
    assert Settings(_env_file=None).llm_mode is None and Settings(_env_file=None).configured_mode() == "smart"  # Stage 2.5


@pytest.mark.parametrize("name", ["llm_request_budget_seconds", "llm_auto_local_seconds", "llm_auto_min_cloud_seconds"])
@pytest.mark.parametrize("value", [0, -1, 8, 30, float("inf")])
def test_no_time_setting_can_reach_the_apps_8_seconds(name, value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{name: value})


def test_what_each_mode_needs(run):
    everything = brain()
    assert {m: everything.refusal(m) for m in MODES} == {"local": None, "cloud": None, "auto": None, "rules": None, "smart": None}
    assert everything.fallback_refusal() is None
    no_cloud = brain(llm_cloud_allowed=False)
    assert no_cloud.refusal("cloud") == "cloud_not_allowed" and no_cloud.refusal("auto") is None and no_cloud.refusal("local") is None
    assert no_cloud.fallback_refusal() == "cloud_not_allowed"
    no_key = brain(llm_cloud_api_key="")
    assert no_key.refusal("cloud") == "no_key" and no_key.fallback_refusal() == "no_key" and no_key.refusal("local") is None
    no_fallback = brain(llm_auto_cloud_fallback_allowed=False)
    assert no_fallback.refusal("cloud") is None and no_fallback.refusal("auto") is None
    assert no_fallback.fallback_refusal() == "fallback_not_allowed"
    off = Intelligence(Settings(_env_file=None), local=local(), cloud=cloud())
    assert [off.refusal(m) for m in MODES] == ["llm_disabled", "llm_disabled", "llm_disabled", None, "llm_disabled"]


def test_a_missing_cloud_key_does_not_stop_the_local_ai(run):
    i = brain("local", llm_cloud_api_key=None, llm_cloud_allowed=False)
    outcome = run(i.ask("is it chilly"))
    assert (outcome.location, outcome.choice) == ("local", TEMPERATURE) and i.cloud.questions == []


def test_cloud_mode_from_the_older_settings_without_permission_sends_nothing_and_is_really_the_rules(run):
    s = Settings(_env_file=None, llm_enabled=True, llm_provider="groq")  # as in Stage 2.3.3, without HOME_LLM_CLOUD_ALLOWED
    i = Intelligence(s, local=local(), cloud=cloud())
    assert (i.selected, i.effective) == ("cloud", "rules")
    outcome = run(i.ask("is it chilly"))
    assert (outcome.location, outcome.reason, outcome.choice) == ("cloud", "cloud_not_allowed", None)
    assert i.cloud.questions == [] and i.local.questions == []


def test_the_server_makes_both_providers_without_contacting_either(monkeypatch, run):
    sent = []

    async def no_network(self, request, **kwargs):
        sent.append(str(request.url))
        raise AssertionError("a request was sent")

    monkeypatch.setattr(httpx.AsyncClient, "send", no_network)
    for mode in ("cloud", "rules"):
        i = make_intelligence(settings(llm_mode=mode))
        assert isinstance(i.local, OllamaProvider) and isinstance(i.cloud, GroqProvider)
        i.start_loading()
        json.dumps(i.info())
        run(i.close())
    assert sent == []


# ---------------------------------------------------------------- B. the saved mode


def test_the_mode_is_saved_and_comes_back_after_a_restart(run):
    db = Database(":memory:")
    first = brain("local")
    first.restore(db)
    first.set_mode("auto", db)
    assert db.get_setting(MODE_KEY) == "auto"
    again = brain("local")  # the same settings, after a restart
    again.restore(db)
    assert (again.selected, again.info()["stored"], again.info()["configured"]) == ("auto", "auto", "local")


def test_the_mode_survives_a_restart_with_a_real_database_file(tmp_path):
    path = str(tmp_path / "home.db")
    first = brain("local")
    first.restore(Database(path))
    first.set_mode("rules", Database(path))
    again = brain("local")
    again.restore(Database(path))
    assert again.selected == "rules" and again.effective == "rules"


def test_an_old_database_without_a_mode_uses_the_settings():
    i = brain("cloud")
    i.restore(Database(":memory:"))
    assert (i.selected, i.info()["stored"], i.info()["notice"]) == ("cloud", None, None)


@pytest.mark.parametrize("stored", ["", "CLOUD", "cloud ", "gpt", "auto;drop table settings", "x" * 500])
def test_a_broken_saved_mode_is_ignored(stored):
    db = Database(":memory:")
    db.set_setting(MODE_KEY, stored)
    i = brain("local")
    i.restore(db)
    assert (i.selected, i.info()["stored"], i.info()["notice"]) == ("local", None, "stored_invalid")


def test_a_saved_cloud_mode_never_sends_after_the_cloud_is_no_longer_allowed(run):
    db = Database(":memory:")
    first = brain("local")
    first.restore(db)
    first.set_mode("cloud", db)
    for extra in ({"llm_cloud_allowed": False}, {"llm_cloud_api_key": None}, {"llm_enabled": False}):
        groq = FakeGroq(groq_reply(kind("get_environment_status", "temperature")))
        s = settings(llm_mode="local", **extra)
        again = Intelligence(s, local=local(), cloud=GroqProvider(s, transport=httpx.MockTransport(groq)), clock=Clock())
        again.restore(db)
        assert again.selected != "cloud" and again.info()["notice"] == "stored_not_allowed" and again.info()["stored"] == "cloud"
        for _ in range(3):
            run(again.ask("is it chilly"))
        assert groq.requests == []
        assert db.get_setting(MODE_KEY) == "cloud"  # kept, and used again if the cloud is allowed again


def test_a_saved_automatic_mode_without_fallback_permission_stays_local_only(run):
    db = Database(":memory:")
    db.set_setting(MODE_KEY, "auto")
    lo, cl = local(error="unreachable"), cloud()
    i = brain("local", lo, cl, llm_auto_cloud_fallback_allowed=False)
    i.restore(db)
    assert i.selected == "auto"
    outcome = run(i.ask("is it chilly"))
    assert (outcome.location, outcome.reason) == ("local", "unreachable") and cl.questions == []


class BrokenDb:
    def __init__(self, read=True):
        self.read = read
        self.saved = None

    def get_setting(self, key, default=None):
        if not self.read:
            raise OSError("disk I/O error")
        return self.saved

    def set_setting(self, key, value):
        raise OSError("database is locked")


def test_a_database_that_cannot_be_read_leaves_the_settings_in_charge():
    i = brain("auto")
    i.restore(BrokenDb(read=False))
    assert i.selected == "auto"


def test_a_mode_that_was_not_saved_is_not_used_or_reported_as_saved(caplog):
    i = brain("local")
    i.restore(Database(":memory:"))
    with pytest.raises(ModeNotSaved):
        i.set_mode("cloud", BrokenDb())
    assert (i.selected, i.info()["stored"]) == ("local", None)
    assert "database is locked" not in caplog.text


def test_many_changes_end_with_the_same_mode_in_memory_and_in_the_database():
    db = Database(":memory:")
    i = brain("local", llm_mode_changes_per_minute=60)
    i.restore(db)
    for mode in ["auto", "cloud", "rules", "local", "cloud", "auto"] * 5:
        i.set_mode(mode, db)
        assert db.get_setting(MODE_KEY) == i.selected == mode


def test_too_many_changes_are_refused_and_change_nothing():
    db = Database(":memory:")
    clock = Clock()
    i = brain("local", clock=clock, llm_mode_changes_per_minute=3)
    i.restore(db)
    for mode in ("auto", "rules", "local"):
        i.set_mode(mode, db)
    with pytest.raises(ModeRefused) as refused:
        i.set_mode("cloud", db)
    assert refused.value.reason == "too_many_changes" and i.selected == "local" == db.get_setting(MODE_KEY)
    clock.now += 61
    i.set_mode("cloud", db)
    assert i.selected == "cloud"


def test_a_mode_the_settings_do_not_allow_cannot_be_chosen():
    db = Database(":memory:")
    for extra, reason in (({"llm_cloud_allowed": False}, "cloud_not_allowed"), ({"llm_cloud_api_key": None}, "no_key")):
        i = brain("local", **extra)
        i.restore(db)
        with pytest.raises(ModeRefused) as refused:
            i.set_mode("cloud", db)
        assert refused.value.reason == reason and i.selected == "local" and db.get_setting(MODE_KEY) is None


# ---------------------------------------------------------------- D. which model is asked


def test_rules_mode_asks_no_model(run):
    i = brain("rules")
    assert run(i.ask("is it chilly")) is None and not i.uses_model
    assert i.local.questions == [] and i.cloud.questions == []


def test_local_mode_only_asks_the_local_ai_even_when_it_fails(run):
    for error in (None, *sorted(FALLBACK_REASONS - {"error"}), "busy"):
        i = brain("local", lo=local(error=error))
        outcome = run(i.ask("is it chilly"))
        assert outcome.location == "local" and i.cloud.questions == [] and outcome.fallback is None
        assert (outcome.reason, outcome.choice) == ((error, None) if error else (None, TEMPERATURE))


def test_cloud_mode_only_asks_the_cloud_even_when_it_fails(run):
    for error in (None, "timeout", "unreachable", "rate_limited", "not_authorized", "invalid_output"):
        i = brain("cloud", cl=cloud(error=error))
        outcome = run(i.ask("is it chilly"))
        assert outcome.location == "cloud" and i.local.questions == [] and outcome.fallback is None


def test_automatic_mode_asks_a_ready_local_ai_and_not_the_cloud(run):
    i = brain("auto")
    outcome = run(i.ask("is it chilly"))
    assert (outcome.location, outcome.choice, outcome.fallback) == ("local", TEMPERATURE, None)
    assert i.local.questions == ["is it chilly"] and i.cloud.questions == []


@pytest.mark.parametrize("reason", sorted(FALLBACK_REASONS))
def test_automatic_mode_asks_the_cloud_once_after_a_technical_local_problem(run, reason):
    lo = local(error=None if reason in ("starting", "error") else reason, state="starting" if reason == "starting" else "ready",
               raises=RuntimeError("broken") if reason == "error" else None)
    i = brain("auto", lo=lo, cl=cloud(choice=SUMMARY))
    outcome = run(i.ask("is it chilly"))
    assert (outcome.location, outcome.choice, outcome.fallback) == ("cloud", SUMMARY, reason)
    assert i.cloud.questions == ["is it chilly"]


@pytest.mark.parametrize("choice", [Choice(intent="action"), Choice(intent="unsupported")])
def test_a_valid_refusal_from_the_local_ai_is_respected_and_never_sent_to_the_cloud(run, choice):
    i = brain("auto", lo=local(choice=choice))
    outcome = run(i.ask("crank up the fan"))
    assert (outcome.location, outcome.choice) == ("local", choice) and i.cloud.questions == []


def test_a_busy_local_ai_gives_a_busy_answer_instead_of_going_round_its_limit(run):
    wait = asyncio.Event()
    i = brain("auto", lo=local(wait=wait))

    async def two():
        first = asyncio.ensure_future(i.ask("first question"))
        await asyncio.sleep(0)
        second = await i.ask("second question")
        wait.set()
        return await first, second

    first, second = run(two())
    assert first.choice == TEMPERATURE and (second.location, second.reason) == ("local", "busy")
    assert i.cloud.questions == []


@pytest.mark.parametrize(
    "extra",
    [{"llm_cloud_allowed": False}, {"llm_auto_cloud_fallback_allowed": False}, {"llm_cloud_api_key": None}],
)
def test_automatic_mode_never_asks_the_cloud_without_both_permissions_and_a_key(run, extra):
    i = brain("auto", lo=local(error="unreachable"), **extra)
    outcome = run(i.ask("is it chilly"))
    assert (outcome.location, outcome.reason, outcome.choice) == ("local", "unreachable", None) and i.cloud.questions == []


def test_when_both_cannot_answer_jarvis_says_so(run):
    i = brain("auto", lo=local(error="unreachable"), cl=cloud(error="rate_limited"))
    outcome = run(i.ask("is it chilly"))
    assert (outcome.both, outcome.reason, outcome.fallback, outcome.choice) == (True, "rate_limited", "unreachable", None)


def test_a_used_up_cloud_quota_sends_nothing_in_automatic_mode(run):
    clock = Clock()
    groq = FakeGroq(groq_reply(kind("get_environment_status", "temperature")))
    s = settings(llm_mode="auto", llm_cloud_requests_per_minute=1)
    i = Intelligence(s, local=local(error="unreachable"), cloud=GroqProvider(s, transport=httpx.MockTransport(groq), clock=clock), clock=clock)
    assert run(i.ask("is it chilly")).choice == TEMPERATURE
    outcome = run(i.ask("is it chilly"))
    assert (outcome.both, outcome.reason) == (True, "rate_limited") and len(groq.requests) == 1


def test_a_local_ai_known_to_be_down_is_not_waited_for_but_is_checked_again(run):
    clock = Clock()
    lo = local(state="unavailable", problem="unreachable")
    i = brain("auto", lo=lo, clock=clock)
    outcome = run(i.ask("is it chilly"))
    assert (outcome.location, outcome.fallback) == ("cloud", "unreachable")
    assert lo.questions == [] and lo.loads == 1  # checked in the background
    # It came back: the next question goes to it again.
    lo.state, lo.problem = "ready", None
    assert run(i.ask("is it chilly")).location == "local" and lo.questions == ["is it chilly"]


# ---------------------------------------------------------------- F. one deadline for each question


def test_local_and_cloud_mode_keep_their_own_limits_inside_the_budget(run):
    for mode, key in (("local", "llm_timeout_seconds"), ("cloud", "llm_cloud_timeout_seconds")):
        i = brain(mode)
        run(i.ask("is it chilly"))
        used = (i.local if mode == "local" else i.cloud).timeouts
        assert used == [pytest.approx(6.0)]
        # Time already spent by the server is taken off.
        i = brain(mode)
        run(i.ask("is it chilly", spent=1.5))
        assert (i.local if mode == "local" else i.cloud).timeouts == [pytest.approx(4.5)]


def test_automatic_mode_gives_the_local_ai_its_share_and_the_cloud_only_what_is_left(run):
    clock = Clock()
    lo, cl = local(clock=clock, takes=10.0), cloud(clock=clock, takes=0.7)
    i = brain("auto", lo=lo, cl=cl, clock=clock)
    start = clock.now
    outcome = run(i.ask("is it chilly"))
    assert lo.timeouts == [pytest.approx(2.5)] and cl.timeouts == [pytest.approx(3.5)]
    assert (outcome.location, outcome.fallback) == ("cloud", "timeout")
    assert clock.now - start <= 6.0


def test_the_whole_fallback_path_never_goes_over_the_budget(run):
    clock = Clock()
    lo, cl = local(clock=clock, takes=99), cloud(clock=clock, takes=99)
    i = brain("auto", lo=lo, cl=cl, clock=clock)
    start = clock.now
    outcome = run(i.ask("is it chilly"))
    assert (outcome.both, outcome.reason) == (True, "timeout")
    assert clock.now - start == pytest.approx(6.0)
    assert 6.0 < 8  # the app's and the voice program's limit


def test_no_fallback_when_too_little_time_is_left(run):
    clock = Clock()
    lo, cl = local(clock=clock, takes=99), cloud(clock=clock)
    i = brain("auto", lo=lo, cl=cl, clock=clock)
    outcome = run(i.ask("is it chilly", spent=4.5))  # the rules or the server were slow: 1.5 seconds are left
    assert lo.timeouts == [pytest.approx(1.5)] and cl.questions == []
    assert (outcome.location, outcome.reason) == ("local", "timeout")
    # The same when the settings leave too little for the cloud.
    clock2 = Clock()
    lo2, cl2 = local(clock=clock2, takes=99), cloud(clock=clock2)
    i = brain("auto", lo=lo2, cl=cl2, clock=clock2, llm_request_budget_seconds=3.0)
    assert run(i.ask("is it chilly")).reason == "timeout" and cl2.questions == []


def test_a_question_that_has_used_up_its_time_reaches_no_model(run):
    for mode in ("local", "cloud", "auto"):
        i = brain(mode)
        outcome = run(i.ask("is it chilly", spent=7.0))
        assert outcome.reason == "timeout" and i.local.questions == [] and i.cloud.questions == []


def test_the_real_time_of_a_fallback_stays_inside_the_budget(run):
    """Real waiting, with short limits: the local AI hangs, the cloud is slow, and the reply still comes in time."""
    budget = 1.2
    lo = OllamaProvider(settings(), transport=httpx.MockTransport(slow_ollama(5.0)))
    cl = GroqProvider(settings(), transport=httpx.MockTransport(FakeGroq(delay=5.0)))
    i = Intelligence(settings(llm_mode="auto", llm_request_budget_seconds=budget, llm_auto_local_seconds=0.4, llm_auto_min_cloud_seconds=0.3), local=lo, cloud=cl)

    async def timed():
        started = asyncio.get_running_loop().time()
        outcome = await i.ask("is it chilly")
        return outcome, asyncio.get_running_loop().time() - started

    outcome, took = run(timed())
    assert (outcome.both, outcome.reason, outcome.fallback) == (True, "timeout", "timeout")
    assert took < budget + 0.3, took
    assert not lo.busy and not cl.busy
    run(i.close())


def slow_ollama(seconds):
    async def answer(request):
        body = json.loads(request.content)
        if not body["messages"]:  # loading the model
            return httpx.Response(200, json={"done": True, "done_reason": "load", "message": {"role": "assistant", "content": ""}})
        await asyncio.sleep(seconds)
        return httpx.Response(200, json={"done": True, "done_reason": "stop", "message": {"role": "assistant", "content": TEMPERATURE.model_dump_json()}})

    return answer


def test_a_provider_that_ignores_its_limit_is_stopped_from_outside(run):
    i = brain("cloud", cl=cloud(ignore_timeout=True), llm_request_budget_seconds=0.3)

    async def timed():
        started = asyncio.get_running_loop().time()
        outcome = await i.ask("is it chilly")
        return outcome, asyncio.get_running_loop().time() - started

    outcome, took = run(timed())
    assert outcome.reason == "timeout" and took < 0.3 + intel.GRACE + 0.3
    assert not i.cloud.busy  # its slot was given back


def test_the_two_models_never_work_on_one_question_at_the_same_time(run):
    log = []
    lo, cl = local(error="timeout"), cloud()
    lo.log = cl.log = log
    run(brain("auto", lo=lo, cl=cl).ask("is it chilly"))
    assert log == [("start", "local"), ("end", "local"), ("start", "cloud"), ("end", "cloud")]


def test_a_cancelled_question_gives_back_both_slots_and_counts_what_was_sent(run):
    s = settings(llm_mode="cloud")
    groq = FakeGroq(delay=5.0)
    cl = GroqProvider(s, transport=httpx.MockTransport(groq))
    lo = OllamaProvider(s, transport=httpx.MockTransport(slow_ollama(5.0)))
    for mode in ("local", "cloud"):
        i = Intelligence(settings(llm_mode=mode), local=lo, cloud=cl)

        async def cancel():
            task = asyncio.ensure_future(i.ask("is it chilly"))
            await asyncio.sleep(0.2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        run(cancel())
    assert not lo.busy and not cl.busy
    assert cl.status()["usage"]["requests"] == 1 and len(groq.requests) == 1  # sent, so counted: it cannot be called back
    run(lo.close())
    run(cl.close())


# ---------------------------------------------------------------- H. changing the mode while a question is answered


def changed_during(run, start_mode, change, lo, cl, **extra):
    """Starts a question, does `change` while the first model is thinking, then lets it finish."""
    wait = asyncio.Event()
    lo.wait = wait if start_mode in ("local", "auto") else None
    cl.wait = wait if start_mode == "cloud" else None
    db = Database(":memory:")
    i = brain(start_mode, lo=lo, cl=cl, **extra)
    i.restore(db)

    async def scenario():
        task = asyncio.ensure_future(i.ask("is it chilly"))
        await until(lambda: lo.questions or cl.questions)
        change(i, db)
        wait.set()
        return await task

    outcome = run(scenario())
    lo.wait = cl.wait = None
    return i, outcome


@pytest.mark.parametrize("to", ["local", "cloud", "rules"])
def test_leaving_automatic_mode_during_a_question_stops_its_fallback(run, to):
    lo, cl = local(error="timeout"), cloud()
    i, outcome = changed_during(run, "auto", lambda i, db: i.set_mode(to, db), lo, cl)
    assert (outcome.location, outcome.reason, outcome.choice) == ("local", "timeout", None) and cl.questions == []


def test_taking_away_cloud_permission_during_a_question_stops_its_fallback(run):
    for setting, value in (("llm_cloud_allowed", False), ("llm_auto_cloud_fallback_allowed", False), ("llm_cloud_api_key", None)):
        lo, cl = local(error="unreachable"), cloud()
        i, outcome = changed_during(run, "auto", lambda i, db: setattr(i._settings, setting, value), lo, cl)
        assert outcome.choice is None and cl.questions == [], setting


def test_an_answer_keeps_the_label_of_the_model_that_chose_it_after_a_mode_change(run):
    i, outcome = changed_during(run, "local", lambda i, db: i.set_mode("cloud", db), local(), cloud())
    assert (outcome.location, outcome.choice) == ("local", TEMPERATURE)
    assert run(i.ask("next question")).location == "cloud"  # new questions use the new mode
    i, outcome = changed_during(run, "cloud", lambda i, db: i.set_mode("local", db), local(), cloud(choice=SUMMARY))
    assert (outcome.location, outcome.choice) == ("cloud", SUMMARY)
    assert run(i.ask("next question")).location == "local"


def test_switching_to_rules_during_a_question_lets_it_finish_once(run):
    lo, cl = local(), cloud()
    i, outcome = changed_during(run, "local", lambda i, db: i.set_mode("rules", db), lo, cl)
    assert outcome.choice == TEMPERATURE and lo.questions == ["is it chilly"]
    assert run(i.ask("next question")) is None and lo.questions == ["is it chilly"]
    assert not lo.busy and not cl.busy


def test_entering_automatic_mode_during_a_local_question_does_not_send_it_to_the_cloud(run):
    lo, cl = local(error="timeout"), cloud()
    i, outcome = changed_during(run, "local", lambda i, db: i.set_mode("auto", db), lo, cl)
    assert outcome.location == "local" and cl.questions == []


# ---------------------------------------------------------------- I. the cloud's limits stay when the mode changes


def groq_brain(clock, groq, mode="cloud", **extra):
    s = settings(llm_mode=mode, **extra)
    return Intelligence(s, local=local(error="unreachable"), cloud=GroqProvider(s, transport=httpx.MockTransport(groq), clock=clock), clock=clock)


def test_changing_the_mode_does_not_reset_the_cloud_counts_or_limits(run):
    clock, db = Clock(), Database(":memory:")
    groq = FakeGroq(groq_reply(kind("get_environment_status", "temperature")))
    i = groq_brain(clock, groq, llm_cloud_requests_per_minute=2)
    i.restore(db)
    run(i.ask("one"))
    run(i.ask("two"))
    cloud_before = i.cloud
    for mode in ("local", "rules", "auto", "cloud"):
        i.set_mode(mode, db)
    assert i.cloud is cloud_before and i.cloud.status()["usage"]["requests"] == 2
    assert run(i.ask("three")).reason == "rate_limited" and len(groq.requests) == 2


def test_a_429_wait_is_kept_across_mode_changes(run):
    clock, db = Clock(), Database(":memory:")
    groq = FakeGroq(httpx.Response(429, headers={"retry-after": "120"}))
    i = groq_brain(clock, groq)
    i.restore(db)
    assert run(i.ask("one")).reason == "rate_limited"
    for mode in ("local", "auto", "cloud", "auto"):
        i.set_mode(mode, db)
        run(i.ask("again"))
    assert len(groq.requests) == 1 and i.cloud.status()["problem"] == "rate_limited"
    clock.now += 121
    groq.answer = groq_reply(kind("get_environment_status", "temperature"))
    assert run(i.ask("later")).choice == TEMPERATURE and len(groq.requests) == 2


def test_automatic_fallback_and_cloud_mode_share_one_quota(run):
    clock, db = Clock(), Database(":memory:")
    groq = FakeGroq(groq_reply(kind("get_environment_status", "temperature")))
    i = groq_brain(clock, groq, mode="auto", llm_cloud_requests_per_minute=2)
    i.restore(db)
    assert run(i.ask("one")).fallback == "unreachable"
    i.set_mode("cloud", db)
    assert run(i.ask("two")).choice == TEMPERATURE
    i.set_mode("auto", db)
    assert (run(i.ask("three")).reason, len(groq.requests)) == ("rate_limited", 2)
    i.set_mode("cloud", db)
    assert (run(i.ask("four")).reason, len(groq.requests)) == ("rate_limited", 2)


# ---------------------------------------------------------------- J. status and loading


def test_the_local_model_is_only_loaded_in_local_and_automatic_mode():
    for mode, loads in (("local", 1), ("auto", 1), ("cloud", 0), ("rules", 0)):
        lo = local(state="unknown")
        i = brain(mode, lo=lo)
        i.start_loading()
        assert lo.loads == loads, mode


def test_quick_mode_changes_do_not_start_load_after_load():
    db, clock = Database(":memory:"), Clock()
    lo = local(state="unknown")
    i = brain("cloud", lo=lo, clock=clock, llm_mode_changes_per_minute=60)
    for mode in ["local", "auto", "cloud", "rules"] * 5:
        i.set_mode(mode, db)
    assert lo.loads == 1  # then it is "starting", and nothing more is started
    lo.state, lo.problem = "unavailable", "unreachable"  # the load failed: it is tried again, but not at every change
    for mode in ["local", "auto"] * 5:
        i.set_mode(mode, db)
    assert lo.loads == 1
    clock.now += i.LOCAL_RECHECK_SECONDS
    for mode in ["local", "auto"] * 5:
        i.set_mode(mode, db)
    assert lo.loads == 2


def test_quick_mode_changes_send_one_load_request_to_the_real_ollama_provider(run):
    loads = []

    async def ollama(request):
        loads.append(json.loads(request.content))
        await asyncio.sleep(0.05)
        return httpx.Response(200, json={"done": True, "done_reason": "load", "message": {"role": "assistant", "content": ""}})

    s = settings(llm_mode="cloud", llm_mode_changes_per_minute=60)
    lo = OllamaProvider(s, transport=httpx.MockTransport(ollama))
    i = Intelligence(s, local=lo, cloud=cloud())
    db = Database(":memory:")

    async def switch():
        for mode in ["local", "auto", "cloud"] * 10:
            i.set_mode(mode, db)
            await asyncio.sleep(0)
        await asyncio.sleep(0.2)

    run(switch())
    assert len(loads) == 1 and loads[0]["messages"] == [] and lo.status()["state"] == "ready"
    run(i.close())


def test_nothing_says_ready_before_it_has_worked(run):
    s = settings(llm_mode="auto")
    i = Intelligence(s, local=OllamaProvider(s, transport=httpx.MockTransport(lambda r: httpx.Response(500))),
                     cloud=GroqProvider(s, transport=httpx.MockTransport(FakeGroq())))
    info = i.info()["providers"]
    assert info["local"]["state"] == "unknown" and info["cloud"]["state"] == "unknown"  # a key alone proves nothing
    assert info["cloud"]["busy"] is False and info["local"]["busy"] is False
    run(i.close())


def test_the_cloud_status_shows_a_refused_key_and_a_used_up_quota(run):
    for response, problem in ((httpx.Response(401), "not_authorized"), (httpx.Response(429, headers={"retry-after": "5"}), "rate_limited")):
        clock = Clock()
        i = groq_brain(clock, FakeGroq(response))
        run(i.ask("is it chilly"))
        assert (i.info()["providers"]["cloud"]["state"], i.info()["providers"]["cloud"]["problem"]) == ("unavailable", problem)


def test_the_mode_information_has_no_secret(run):
    i = make_intelligence(settings(llm_mode="auto", api_token="the-api-token-1234", mqtt_password="the-mqtt-password-5678"))
    text = json.dumps(i.info()) + json.dumps(i.status())
    for secret in (KEY, "the-api-token-1234", "the-mqtt-password-5678", "SYSTEM", "house_tool_choice"):
        assert secret not in text
    run(i.close())


def test_closing_closes_both_even_when_one_fails(run):
    lo, cl = local(), cloud()

    async def broken():
        raise RuntimeError("cannot close")

    lo.close = broken
    run(brain(lo=lo, cl=cl).close())
    assert cl.closed


# ---------------------------------------------------------------- G. what reaches the cloud


@pytest.mark.parametrize(
    ("mode", "extra"),
    [("local", {}), ("rules", {}), ("auto", {"llm_auto_cloud_fallback_allowed": False}), ("auto", {"llm_cloud_allowed": False}),
     ("cloud", {"llm_cloud_allowed": False}), ("cloud", {"llm_cloud_api_key": None})],
)
def test_no_cloud_request_where_it_is_not_allowed(run, mode, extra):
    clock = Clock()
    groq = FakeGroq(groq_reply(kind("get_environment_status", "temperature")))
    s = settings(llm_mode=mode, **extra)
    i = Intelligence(s, local=local(error="unreachable"), cloud=GroqProvider(s, transport=httpx.MockTransport(groq), clock=clock), clock=clock)
    for _ in range(5):
        run(i.ask("is it chilly"))
    assert groq.requests == []


def test_a_fallback_sends_the_cloud_only_the_question(run):
    clock = Clock()
    groq = FakeGroq(groq_reply(kind("get_environment_status", "temperature")))
    i = groq_brain(clock, groq, mode="auto", api_token="the-api-token-1234", mqtt_password="the-mqtt-password-5678")
    run(i.ask("is it chilly in there"))
    body = groq.bodies()[0]
    assert body["messages"][1] == {"role": "user", "content": "is it chilly in there"} and len(body["messages"]) == 2
    sent = groq.requests[0].content.decode()
    for secret in ("the-api-token-1234", "the-mqtt-password-5678", KEY):
        assert secret not in sent
