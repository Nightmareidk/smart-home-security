import asyncio
import logging
import secrets
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response

from .config import Settings
from .db import Database
from .hub import CommandFailed, CommandRefused, Hub, SilenceRefused
from . import analytics, chat_history, jarvis
from . import jarvis_answers
from .conversation import IDLE_SECONDS, Conversations
from .alarm import silence_problems
from .intelligence import MODE_KEY, Intelligence, ModeNotSaved, ModeRefused, make_intelligence, mode_info
from .models import (CONVERSATION_ID_OR_NEW, ActuatorCommand, ActuatorName, ArmedCommand, ConversationTitle, DoorCommand,
                     HistorySettings, JarvisModeRequest, JarvisRequest, LabResult, SilenceCommand)
from .mqtt import MqttBridge
from .version import __version__

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("home")

settings = Settings()
if settings.api_token == "change-me":
    log.warning("HOME_API_TOKEN is the default. Fine for development, never for a real setup.")

# JARVIS's language models and intelligence mode (intelligence.py), or None when HOME_LLM_ENABLED is false. Tests put one
# fake provider here instead, so this name is kept from before the modes.
make_provider = make_intelligence


@asynccontextmanager
async def lifespan(app: FastAPI):
    db = Database(settings.db_path)
    bridge = MqttBridge(settings) if settings.mqtt_enabled else None
    hub = Hub(settings, db, bridge.publish if bridge else (lambda *a, **k: False))
    loop = asyncio.get_running_loop()
    if bridge:
        bridge.on_message = lambda *message: asyncio.run_coroutine_threadsafe(hub.handle_message(*message), loop)
        bridge.on_connected, bridge.on_disconnected, bridge.on_refused_login = hub.mqtt_up, hub.mqtt_down, hub.mqtt_refused
        bridge.on_refused_command = lambda topic: asyncio.run_coroutine_threadsafe(hub.command_refused(topic), loop)
        bridge.start()
    ticker = asyncio.create_task(hub.run_ticker())
    # JARVIS's optional language models. None when they are off. In local and automatic mode, loading the local one
    # (about 10 seconds) starts now, in the background: the server does not wait for it, and works without it. Nothing
    # is sent to the cloud here, and nothing is loaded in cloud or rules mode.
    llm = make_provider(settings)
    if isinstance(llm, Intelligence):
        llm.restore(db)
        log.info("JARVIS intelligence mode: %s (from the settings: %s)", llm.selected, settings.configured_mode())
    status = llm.status() if llm else None
    if status:
        log.info("JARVIS language model: %s (%s), model %s, state %s", llm.name, llm.location, status["model"], status["state"])
        if status["problem"] in ("cloud_not_allowed", "no_key"):
            log.warning("The cloud model will not be used (%s), so JARVIS uses its rules. See docs/JARVIS_LLM.md.", status["problem"])
    if llm:
        llm.start_loading()
    app.state.hub, app.state.bridge, app.state.llm = hub, bridge, llm
    app.state.conversations = Conversations()  # JARVIS's short memory: in memory only (docs/JARVIS_MEMORY.md)
    try:
        chat_history.forget_old(db)  # Stage 2.5: saved conversations older than the retention period
    except Exception as e:
        log.warning("Old conversations could not be deleted (%s).", type(e).__name__)
    try:
        yield
    finally:
        ticker.cancel()
        if llm:
            await llm.close()
        if bridge:
            bridge.stop()


app = FastAPI(title="Smart Home Security", version=__version__, lifespan=lifespan, docs_url="/docs" if settings.env == "dev" else None, redoc_url=None, openapi_url="/openapi.json" if settings.env == "dev" else None)

if settings.cors_origins:
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"], allow_headers=["Authorization", "Content-Type"])


# ---- protection: token check and a simple per-client rate limit ---------------

_hits: dict[str, deque] = defaultdict(deque)


def _token_ok(candidate: str | None) -> bool:
    return bool(candidate) and secrets.compare_digest(candidate.encode(), settings.api_token.encode())


async def require_auth(request: Request, authorization: Annotated[str | None, Header()] = None) -> None:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not _token_ok(token):
        raise HTTPException(status_code=401, detail="Not authorised")
    now = time.monotonic()
    hits = _hits[request.client.host if request.client else "unknown"]
    while hits and now - hits[0] > 60:
        hits.popleft()
    if len(hits) >= settings.rate_limit_per_minute:
        raise HTTPException(status_code=429, detail="Too many requests")
    hits.append(now)


Auth = Depends(require_auth)


def get_hub(request: Request) -> Hub:
    return request.app.state.hub


HubDep = Annotated[Hub, Depends(get_hub)]


# ---- routes ------------------------------------------------------------------


@app.get("/api/health")
async def health(hub: HubDep):
    bridge = app.state.bridge
    return {"ok": True, "mqtt": bool(bridge and bridge.connected), "version": __version__}


@app.get("/api/state", dependencies=[Auth])
async def state(hub: HubDep):
    return hub.snapshot()


@app.get("/api/alerts", dependencies=[Auth])
async def alerts(hub: HubDep, limit: Annotated[int, Query(ge=1, le=200)] = 50, open: bool = False):
    return hub.db.alerts(limit, only_open=open)


# The ordinary list only has the newest alerts, so an older critical alert might not be in it. This has all of them,
# in pages. A plain "def" for the same reason as analytics below.
@app.get("/api/alerts/critical", dependencies=[Auth])
def critical_alerts(hub: HubDep, limit: Annotated[int, Query(ge=1, le=200)] = 50, before: Annotated[int | None, Query(ge=1)] = None):
    total, found = hub.db.open_critical_alerts(limit + 1, before)  # one extra, to know if there is another page
    page = found[:limit]
    return {"total": total, "alerts": page, "next_before": page[-1]["id"] if len(found) > limit else None}


@app.post("/api/alerts/{alert_id}/ack", dependencies=[Auth])
async def ack_alert(alert_id: int, hub: HubDep):
    if not hub.db.ack_alert(alert_id):
        raise HTTPException(status_code=404, detail="No such alert")
    await hub.broadcast({"type": "acknowledged", "data": {"id": alert_id}})
    return {"ok": True}


@app.get("/api/readings/{metric}", dependencies=[Auth])
async def readings(
    metric: str,
    hub: HubDep,
    limit: Annotated[int, Query(ge=1, le=2000)] = 200,
    since_seconds: Annotated[float, Query(ge=0, le=30 * 86400)] = 3600,
):
    rows = hub.readings(metric, limit, since_seconds)
    if rows is None:
        raise HTTPException(status_code=400, detail="Bad metric name")
    return rows


# A plain "def", so FastAPI runs it in a worker thread and the server keeps answering in the meantime.
@app.get("/api/analytics", dependencies=[Auth])
def sensor_analytics(hub: HubDep, range_name: Annotated[analytics.RangeName, Query(alias="range")]):
    return analytics.build(hub.db, range_name, hub.now())


@app.get("/api/access", dependencies=[Auth])
async def access(hub: HubDep, limit: Annotated[int, Query(ge=1, le=200)] = 50):
    return hub.db.access_log(limit)


@app.post("/api/actuators/{name}", dependencies=[Auth])
async def actuator(name: ActuatorName, cmd: ActuatorCommand, hub: HubDep):
    try:
        return hub.set_actuator(name, cmd)
    except CommandRefused as e:
        raise HTTPException(status_code=403, detail=str(e))
    except CommandFailed as e:
        raise HTTPException(status_code=503, detail=str(e))


@app.get("/api/alarm", dependencies=[Auth])
async def alarm(hub: HubDep):
    problems = silence_problems(hub.tools)
    return {"can_silence": not problems, "reasons": problems, "alarm": hub.tools.get_device_status()["devices"]["buzzer"]}


# The Hub checks the safety rules again here, whatever the app showed. This must stay "async def": it then runs on the
# same loop as the messages from the house, so none of them can arrive between the check and the command.
@app.post("/api/alarm/silence", dependencies=[Auth])
async def silence_alarm(cmd: SilenceCommand, hub: HubDep):
    try:
        hub.set_actuator("buzzer", ActuatorCommand(action="off"))
    except SilenceRefused as e:
        return JSONResponse(status_code=409, content={"detail": str(e), "reasons": e.problems})
    except CommandFailed as e:
        raise HTTPException(status_code=503, detail=str(e))
    return {
        "result": "sent",
        "message": "The command was sent, but the alarm has not confirmed it yet.",
        "alarm": hub.tools.get_device_status()["devices"]["buzzer"],
    }


@app.post("/api/door", dependencies=[Auth])
async def door(cmd: DoorCommand, hub: HubDep):
    try:
        return hub.set_door(cmd)
    except CommandRefused as e:
        raise HTTPException(status_code=403, detail=str(e))
    except CommandFailed as e:
        raise HTTPException(status_code=503, detail=str(e))


@app.post("/api/armed", dependencies=[Auth])
async def armed(cmd: ArmedCommand, hub: HubDep):
    await hub.set_armed(cmd.armed)
    return {"armed": cmd.armed}


# "async def": a question that waits for the language model only waits on the network, so the server keeps handling the
# house and the app meanwhile.
@app.post("/api/jarvis", dependencies=[Auth])
async def ask_jarvis(req: JarvisRequest, hub: HubDep, request: Request):
    # Stage 2.3.7: an app that sends "conversation" ("new", or the id it got back) gets follow-ups. Without it, every
    # question is on its own, exactly as before (older apps, scripts).
    memory = _conversations(request).open(req.conversation) if req.conversation is not None else None
    reply = await jarvis.run(hub, req.text, request.app.state.llm, memory, spoken=req.spoken)
    return _saved(hub, req.history, req.text, _reply_json(reply, memory), spoken=req.spoken)


def _saved(hub: Hub, history: str | None, words: str, answer: dict, spoken: bool) -> dict:
    """Stage 2.5: adds the question and answer to the saved conversation, when the app asked for it and history is on."""
    if history is not None:
        try:
            saved = chat_history.record(hub.db, history, words, answer, spoken)
        except Exception as e:  # a full disk must never stop JARVIS from answering
            log.warning("The conversation could not be saved (%s).", type(e).__name__)
            saved = None
        if saved:
            answer["history_id"] = saved
    return answer


def _reply_json(reply: jarvis.Reply, memory) -> dict:
    answer = {"ok": reply.ok, "reply": reply.text, "intent": reply.intent, "understood_by": reply.understood_by}
    speech = jarvis_answers.spoken(reply.text)
    if speech != reply.text:
        answer["speech"] = speech  # Stage 2.5: shorter words to SAY; "reply" is always the whole answer to show
    if reply.command:  # Stage 2.3.8: a command was sent: "confirmed" by the board, "pending" or "failed"
        answer["command_status"] = reply.command
    if memory is not None:
        answer["conversation"] = memory.id  # send this with the next question of the same conversation
        if reply.followup:
            answer["followup"] = True  # understood with the conversation's last question
    if reply.fallback:  # only when automatic mode used the cloud because the local AI could not answer
        answer["fallback"] = {"from": reply.fallback_from, "reason": reply.fallback}
    if reply.suggestions:  # only when JARVIS asks what was meant: whole read-only questions, written by JARVIS
        answer["suggestions"] = list(reply.suggestions)
    if reply.intent == "ambiguous" and reply.options in (("period",), ("narrow",)):
        answer["asks"] = reply.options[0]  # Stage 2.3.6: which period, or fewer things at once (older apps ignore it)
    return answer


# ---- Stage 2.4: speaking to JARVIS from the phone --------------------------------------------------------------
# The phone records (push to talk), and sends the recording here with the token. The laptop's speech service
# (ai/jarvis/speech_service.py, 127.0.0.1 only, the models loaded once) turns it into words; the words go through the SAME
# jarvis.run as typed text (every guard, command rule and the conversation's memory); the reply is spoken by Piper and
# kept in memory for VOICE_AUDIO_SECONDS so the phone can play it. Nothing is saved: no recording, no words, no reply audio.
VOICE_MAX_BYTES = 2_000_000
VOICE_AUDIO_SECONDS = 120.0
VOICE_AUDIO_KEPT = 20
VOICE_NOT_CAUGHT = "Sorry, I did not catch that. Please try again."
VOICE_PHANTOMS = {"", "you", "thank you", "thanks", "thank you for watching", "thanks for watching", "bye"}  # Whisper on silence
_voice_audio: "dict[str, tuple[float, bytes]]" = {}


async def _speech(path: str, body: bytes | dict) -> "httpx.Response":
    import httpx

    async with httpx.AsyncClient(base_url=settings.speech_url, timeout=20.0) as client:
        kwargs = {"json": body} if isinstance(body, dict) else {"content": body}
        return await client.post(path, headers={"Authorization": f"Bearer {settings.api_token}"}, **kwargs)


@app.post("/api/jarvis/voice", dependencies=[Auth])
async def ask_jarvis_by_voice(request: Request, hub: HubDep,
                              conversation: Annotated[str | None, Query(pattern=CONVERSATION_ID_OR_NEW)] = None,
                              history: Annotated[str | None, Query(pattern=CONVERSATION_ID_OR_NEW)] = None):
    """The body is the recording (m4a, webm or wav), at most VOICE_MAX_BYTES and 15 seconds. The answer is the same as for
    typed text, plus what was heard ("heard") and where to fetch the spoken reply ("audio", or null)."""
    declared = int(request.headers.get("content-length") or 0)
    if declared > VOICE_MAX_BYTES:
        raise HTTPException(status_code=413, detail="The recording is too large.")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > VOICE_MAX_BYTES:
            raise HTTPException(status_code=413, detail="The recording is too large.")
    if not data:
        raise HTTPException(status_code=422, detail="The recording is empty.")
    try:
        heard = await _speech("/transcribe", bytes(data))
    except Exception:
        raise HTTPException(status_code=503, detail="Speaking to JARVIS from the phone is not available: the laptop's "
                                                    "speech service is not running (ai/jarvis/speech_service.py).") from None
    finally:
        data.clear()
    if heard.status_code != 200:
        detail = heard.json().get("detail", "The recording could not be read.") if heard.headers.get("content-type", "").startswith("application/json") else "The recording could not be read."
        raise HTTPException(status_code=422, detail=detail)
    text = " ".join(str(heard.json().get("text", "")).split())[:200]
    memory = _conversations(request).open(conversation) if conversation is not None else None
    if text.lower().strip(" .,!?") in VOICE_PHANTOMS:
        answer = {"ok": False, "reply": VOICE_NOT_CAUGHT, "intent": "not_heard", "understood_by": "rules"}
        if memory is not None:
            answer["conversation"] = memory.id
    else:
        answer = _reply_json(await jarvis.run(hub, text, request.app.state.llm, memory, spoken=True), memory)
    answer["heard"] = text
    answer["audio"] = await _spoken(answer.get("speech") or answer["reply"])
    return _saved(hub, history, text or "(nothing heard)", answer, spoken=True)


# ---- Stage 2.5: saved conversations (app/chat_history.py). Shared by everyone with the token: there are no accounts.
@app.get("/api/jarvis/history", dependencies=[Auth])
def history_list(hub: HubDep):
    return {**chat_history.settings(hub.db), "conversations": hub.db.chat_list(chat_history.MAX_CONVERSATIONS_LISTED)}


@app.get("/api/jarvis/history/{history_id}", dependencies=[Auth])
def history_conversation(history_id: str, hub: HubDep):
    found = chat_history.conversation(hub.db, history_id)
    if found is None:
        raise HTTPException(status_code=404, detail="This conversation is not saved.")
    return found


@app.patch("/api/jarvis/history/{history_id}", dependencies=[Auth])
def history_rename(history_id: str, body: ConversationTitle, hub: HubDep):
    title = " ".join(body.title.split())
    if not title or not chat_history.ID.match(history_id) or not hub.db.chat_set_title(history_id, title, named=True):
        raise HTTPException(status_code=404, detail="This conversation is not saved.")
    return {"id": history_id, "title": title}


@app.delete("/api/jarvis/history/{history_id}", dependencies=[Auth])
def history_delete(history_id: str, hub: HubDep):
    if not chat_history.ID.match(history_id) or not hub.db.chat_delete(history_id):
        raise HTTPException(status_code=404, detail="This conversation is not saved.")
    return {"deleted": 1}


@app.delete("/api/jarvis/history", dependencies=[Auth])
def history_clear(hub: HubDep):
    return {"deleted": hub.db.chat_delete()}


@app.put("/api/jarvis/history-settings", dependencies=[Auth])
def history_settings(body: HistorySettings, hub: HubDep):
    return chat_history.save_settings(hub.db, body.enabled, body.retention_days)


async def _spoken(text: str) -> str | None:
    """Piper's reply, kept in memory for a short while under a random name; None if it could not be made."""
    now = time.monotonic()
    for key in [k for k, (at, _) in _voice_audio.items() if now - at > VOICE_AUDIO_SECONDS]:
        _voice_audio.pop(key, None)
    try:
        r = await _speech("/speak", {"text": text})
    except Exception:
        return None
    if r.status_code != 200:
        return None
    while len(_voice_audio) >= VOICE_AUDIO_KEPT:
        _voice_audio.pop(next(iter(_voice_audio)))
    key = secrets.token_urlsafe(16)
    _voice_audio[key] = (now, r.content)
    return f"/api/jarvis/voice/audio/{key}"


@app.get("/api/jarvis/voice/audio/{key}", dependencies=[Auth])
async def voice_audio(key: str):
    found = _voice_audio.get(key)
    if found is None or time.monotonic() - found[0] > VOICE_AUDIO_SECONDS:
        raise HTTPException(status_code=404, detail="This spoken reply is gone.")
    return Response(content=found[1], media_type="audio/wav", headers={"Cache-Control": "no-store"})


def _conversations(request: Request) -> Conversations:
    if getattr(request.app.state, "conversations", None) is None:
        request.app.state.conversations = Conversations()
    return request.app.state.conversations


# Stage 2.3.7: this server keeps short conversations (an app only sends "conversation" when it sees this).
MEMORY_INFO = {"idle_minutes": IDLE_SECONDS // 60}


@app.get("/api/jarvis/status", dependencies=[Auth])
async def jarvis_status(request: Request):
    """If JARVIS has a language model, and if it can be used. Never an error's text, a prompt or a setting.

    llm is the model that new questions go to first, as before the modes. mode has both models and the mode.
    """
    llm = request.app.state.llm
    if isinstance(llm, Intelligence):
        status = llm.status()
        return {"llm": {"enabled": True, **status} if status else {"enabled": False}, "mode": llm.info(), "memory": MEMORY_INFO}
    return {"llm": {"enabled": True, **llm.status()} if llm else {"enabled": False}, "memory": MEMORY_INFO}


def _mode_info(request: Request, hub: Hub) -> dict:
    llm = request.app.state.llm
    if isinstance(llm, Intelligence):
        return llm.info()
    return mode_info(settings, None, hub.db.get_setting(MODE_KEY))


MODE_REFUSED = {
    "llm_disabled": "The language models are turned off on the server (HOME_LLM_ENABLED), so only the built-in rules can be used.",
    "cloud_not_allowed": "Cloud processing is not allowed on the server (HOME_LLM_CLOUD_ALLOWED).",
    "no_key": "The server has no cloud AI key.",
}
_off_mode_changes: deque = deque()  # when the models are off, "rules" can still be saved


@app.get("/api/jarvis/mode", dependencies=[Auth])
async def jarvis_mode(request: Request, hub: HubDep):
    """The intelligence mode: chosen, really used, allowed, and how each model is. Never a key or an error's text."""
    return _mode_info(request, hub)


# Everyone with the API token can change this, as everyone with it can lock the door: there are no separate users or
# administrators. Only a mode can be sent. What is allowed is decided by the server's settings alone.
@app.put("/api/jarvis/mode", dependencies=[Auth])
async def set_jarvis_mode(req: JarvisModeRequest, request: Request, hub: HubDep):
    llm = request.app.state.llm
    try:
        if isinstance(llm, Intelligence):
            llm.set_mode(req.mode, hub.db)
        else:
            _save_mode_without_models(req.mode, hub)
    except ModeRefused as e:
        if e.reason == "too_many_changes":
            raise HTTPException(status_code=429, detail="Too many mode changes. Wait a minute.")
        return JSONResponse(status_code=403, content={"detail": MODE_REFUSED[e.reason], "reason": e.reason})
    except ModeNotSaved:
        raise HTTPException(status_code=503, detail="The mode could not be saved, so it was not changed.")
    return _mode_info(request, hub)


def _save_mode_without_models(mode: str, hub: Hub) -> None:
    now = time.monotonic()
    while _off_mode_changes and now - _off_mode_changes[0] >= 60:
        _off_mode_changes.popleft()
    if len(_off_mode_changes) >= settings.llm_mode_changes_per_minute:
        raise ModeRefused("too_many_changes")
    _off_mode_changes.append(now)
    if mode != "rules":
        raise ModeRefused("llm_disabled")
    try:
        hub.db.set_setting(MODE_KEY, mode)
    except Exception as e:
        log.warning("The JARVIS mode could not be saved (%s).", type(e).__name__)
        raise ModeNotSaved() from None


@app.get("/api/lab-results", dependencies=[Auth])
async def lab_results(hub: HubDep, limit: Annotated[int, Query(ge=1, le=100)] = 20):
    return hub.db.lab_results(limit)


@app.post("/api/lab-results", dependencies=[Auth], status_code=201)
async def add_lab_result(result: LabResult, hub: HubDep):
    return {"id": hub.add_lab_result(result)}


@app.websocket("/ws")
async def live(ws: WebSocket, token: str | None = None):
    if not _token_ok(token):
        await ws.close(code=1008)
        return
    hub: Hub = ws.app.state.hub
    await ws.accept()
    hub.clients.add(ws)
    try:
        await ws.send_json(hub.state_message())
        while True:
            await ws.receive_text()  # the app does not send anything; this just notices a disconnect
    except WebSocketDisconnect:
        pass
    finally:
        hub.clients.discard(ws)
