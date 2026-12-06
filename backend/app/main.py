import asyncio
import logging
import secrets
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .config import Settings
from .db import Database
from .hub import CommandFailed, CommandRefused, Hub, SilenceRefused
from . import analytics, jarvis
from .alarm import silence_problems
from .llm import make_provider
from .models import ActuatorCommand, ActuatorName, ArmedCommand, DoorCommand, JarvisRequest, LabResult, SilenceCommand
from .mqtt import MqttBridge
from .version import __version__

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("home")

settings = Settings()
if settings.api_token == "change-me":
    log.warning("HOME_API_TOKEN is the default. Fine for development, never for a real setup.")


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
    # JARVIS's optional language model. None when it is off. Loading the local one takes about 10 seconds, so it starts
    # now, in the background: the server does not wait for it, and works without it. The cloud one sends nothing here.
    llm = make_provider(settings)
    if llm:
        status = llm.status()
        log.info("JARVIS language model: %s (%s), model %s, state %s", llm.name, llm.location, status["model"], status["state"])
        if status["problem"] in ("cloud_not_allowed", "no_key"):
            log.warning("The cloud model will not be used (%s), so JARVIS uses its rules. See docs/JARVIS_LLM.md.", status["problem"])
        llm.start_loading()
    app.state.hub, app.state.bridge, app.state.llm = hub, bridge, llm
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
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type"])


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
    reply = await jarvis.run(hub, req.text, request.app.state.llm)
    return {"ok": reply.ok, "reply": reply.text, "intent": reply.intent, "understood_by": reply.understood_by}


@app.get("/api/jarvis/status", dependencies=[Auth])
async def jarvis_status(request: Request):
    """If JARVIS has a language model, and if it can be used. Never an error's text, a prompt or a setting."""
    llm = request.app.state.llm
    return {"llm": {"enabled": True, **llm.status()} if llm else {"enabled": False}}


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
