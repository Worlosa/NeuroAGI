"""
server.py — the brain as a FULL-DUPLEX, MULTI-TENANT service, assembled and ready.

This is the production runtime, not just an HTTP wrapper: on startup it wires
the whole cortex around the kernel — ingress pump, scheduler, policy gate,
reflex arc, outbound channels — so a deployed brain filters, reacts and
intervenes out of the box. Hosts and devices talk to it two ways:

  REST (request/response)
    POST /remember              store anything
    GET  /recall                read back what's alive
    POST /forget/{id}           forget on purpose
    POST /reinforce/{id}        keep alive
    GET  /capabilities          list registered agents/skills
    POST /capabilities/register plug in an agent/skill (local/http/mcp)
    POST /invoke                brain -> agent  (call out)
    POST /ingest                agent/device -> brain. An envelope body
                                ({"modality": ...}) takes the multimodal front
                                door INCLUDING the reflex fast path; anything
                                else is a plain bus ingest (legacy shape).
    POST /confirm/{pending_id}  approve/cancel a high-side-effect action
    POST /tick                  run one heartbeat now
    GET  /health

  WS /channel/{device}?token=...&key=...  (full duplex — the live wire)

Identity & tenancy (GAP_ANALYSIS P0-1/P0-2):
  Every request is authenticated at the edge. An `Authorization: Bearer <token>`
  (or `?token=` on the WS) is resolved to a SUBJECT; the caller may NOT
  self-report it. Each subject gets its own runtime (brain + cortex + local
  skills) built once and cached, all over one shared Store — a single process
  serves N users with their data fully isolated, and the heartbeat sweeps every
  active subject. Default auth is `open` (one owner = BRAIN_SUBJECT), so the
  single-tenant path is unchanged; set BRAIN_AUTH=token + BRAIN_TOKENS to go
  multi-user. The WS additionally requires a device's minted key if one was
  registered (capability `device:<id>`); unregistered devices stay open (dev).

  Known limitation: the capability *registry* table is keyed by name, not by
  subject — local handlers are per-runtime (isolated) but stored capability rows
  are shared. Subject-scoping that registry is the remaining P0-2 sub-item.

Extending the deployment (LLM triage, nightly sleep, custom perceivers/rules)
does not mean editing this file: set BRAIN_EXTENSIONS to a comma-separated list
of modules, each exposing `async def setup(rt)`. The Runtime handle gives them
brain/ingress/reflex/gate/channels.

Env knobs: BRAIN_SUBJECT, BRAIN_AUTH (open|token), BRAIN_TOKENS
("tok1:alice,tok2:bob"), BRAIN_TICK_SECONDS, DATABASE_URL, BRAIN_DB_SCHEMA
(dedicated Postgres schema to isolate this deployment; default = public),
BRAIN_QUIET ("22-8" or "off"), BRAIN_DAILY_BUDGET, BRAIN_EXTENSIONS.

Run:  uvicorn brain.server:app
"""
from __future__ import annotations

import asyncio
import importlib
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Optional

from fastapi import (
    Body,
    FastAPI,
    Header,
    HTTPException,
    WebSocket,
    WebSocketDisconnect,
)

from cortex import (
    Channels,
    Ingress,
    PolicyGate,
    Reflex,
    archive_perceiver,
    confirm_pending,
    ingest_signal,
    install_scheduler,
)

from .auth import OpenAuth, TokenAuth, authorize_capability, bearer
from .capabilities import todo
from .core import Brain
from .store import InMemoryStore, PostgresStore

TICK_SECONDS = float(os.environ.get("BRAIN_TICK_SECONDS", "30"))
SUBJECT = os.environ.get("BRAIN_SUBJECT", "owner")


@dataclass
class Runtime:
    """Everything an extension may plug into — one handle, no globals to hunt."""
    brain: Brain
    ingress: Ingress
    reflex: Reflex
    gate: PolicyGate
    channels: Channels


# process-wide singletons: one store + one authenticator, a runtime per subject
_store = None
_auth = None
_runtimes: dict[str, Runtime] = {}


def _auth_from_env():
    if os.environ.get("BRAIN_AUTH", "open").lower() == "token":
        tokens: dict[str, str] = {}
        for pair in filter(None, os.environ.get("BRAIN_TOKENS", "").split(",")):
            tok, _, subj = pair.partition(":")
            if tok.strip() and subj.strip():
                tokens[tok.strip()] = subj.strip()
        return TokenAuth(tokens)
    return OpenAuth(SUBJECT)


def _quiet_from_env() -> Optional[tuple]:
    raw = os.environ.get("BRAIN_QUIET", "22-8")
    if raw.lower() in ("off", "none", ""):
        return None
    start, _, end = raw.partition("-")
    return (float(start), float(end))


async def _build_runtime_for(subject: str) -> Runtime:
    """Assemble one subject's full-duplex cortex over the shared store."""
    b = Brain(_store, subject=subject)
    await todo.install(b)

    channels = Channels(b)
    channels.install()                                   # re-flush outbox every tick
    import time as _time                                 # anchor quiet to LOCAL midnight
    lt = _time.localtime()
    anchor = _time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
    gate = PolicyGate(b, quiet=_quiet_from_env(), day_anchor=anchor,
                      daily_budget=int(os.environ.get("BRAIN_DAILY_BUDGET", "5")))
    await gate.install()
    reflex = Reflex(b, gate=gate, channels=channels)
    ingress = Ingress(b)
    ingress.register("*", archive_perceiver())
    ingress.install()
    install_scheduler(b)

    runtime = Runtime(brain=b, ingress=ingress, reflex=reflex,
                      gate=gate, channels=channels)
    for name in filter(None, os.environ.get("BRAIN_EXTENSIONS", "").split(",")):
        mod = importlib.import_module(name.strip())
        await mod.setup(runtime)
    return runtime


async def _runtime_for(subject: str) -> Runtime:
    rt = _runtimes.get(subject)
    if rt is None:
        rt = await _build_runtime_for(subject)
        _runtimes[subject] = rt
    return rt


async def _heartbeat() -> None:
    while True:
        await asyncio.sleep(TICK_SECONDS)
        try:
            if _runtimes:
                any_brain = next(iter(_runtimes.values())).brain
                await any_brain.memories.decay_sweep_all()   # forget stale, EVERY scope
            for rt in list(_runtimes.values()):              # then proactive watchers
                await rt.brain.tick()
        except Exception:
            pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _store, _auth
    dsn = os.environ.get("DATABASE_URL")
    _store = (await PostgresStore(dsn, schema=os.environ.get("BRAIN_DB_SCHEMA")).connect()
              if dsn else InMemoryStore())
    _auth = _auth_from_env()
    await _runtime_for(SUBJECT)                # warm the default owner (health/liveness)
    hb = asyncio.create_task(_heartbeat())
    try:
        yield
    finally:
        hb.cancel()


app = FastAPI(title="neuroagi-core", version="0.3.0", lifespan=lifespan)


async def _principal(authorization: Optional[str]) -> str:
    """Resolve the authenticated subject, or 401. The caller never self-reports."""
    if _auth is None:
        raise HTTPException(503, "brain not ready")
    subject = await _auth.subject_for(bearer(authorization))
    if subject is None:
        raise HTTPException(401, "unauthenticated")
    return subject


async def _authed_runtime(authorization: Optional[str]) -> Runtime:
    return await _runtime_for(await _principal(authorization))


@app.get("/health")
async def health():
    if not _runtimes:
        raise HTTPException(503, "brain not ready")
    owner = _runtimes.get(SUBJECT) or next(iter(_runtimes.values()))
    return {"ok": True, "subject": owner.brain.subject, "tick_seconds": TICK_SECONDS,
            "tenants": sorted(_runtimes), "channels": owner.channels.connected(),
            "watchers": len(owner.brain.watchers)}


@app.post("/remember")
async def remember(payload: dict = Body(...), authorization: Optional[str] = Header(None)):
    rt = await _authed_runtime(authorization)
    m = await rt.brain.remember(
        payload.get("body", {}),
        kind=payload.get("kind", "note"),
        tags=payload.get("tags", []),
        source=payload.get("source", "self"),
        salience=payload.get("salience", 0.5),
        idem=payload.get("idem"),
    )
    return m.to_dict()


@app.get("/recall")
async def recall(query: Optional[str] = None, kind: Optional[str] = None,
                 limit: int = 20, authorization: Optional[str] = Header(None)):
    rt = await _authed_runtime(authorization)
    rows = await rt.brain.recall(query=query, kind=kind, limit=limit)
    return [m.to_dict() for m in rows]


@app.post("/forget/{mid}")
async def forget(mid: int, authorization: Optional[str] = Header(None)):
    rt = await _authed_runtime(authorization)
    m = await rt.brain.forget(mid)
    if not m:
        raise HTTPException(404, "not found")
    return m.to_dict()


@app.post("/reinforce/{mid}")
async def reinforce(mid: int, amount: float = 0.2,
                    authorization: Optional[str] = Header(None)):
    rt = await _authed_runtime(authorization)
    m = await rt.brain.reinforce(mid, amount)
    if not m:
        raise HTTPException(404, "not found")
    return m.to_dict()


@app.get("/capabilities")
async def capabilities(authorization: Optional[str] = Header(None)):
    rt = await _authed_runtime(authorization)
    return await rt.brain.bus.capabilities()


@app.post("/capabilities/register")
async def register(payload: dict = Body(...), authorization: Optional[str] = Header(None)):
    rt = await _authed_runtime(authorization)
    return await rt.brain.bus.register(
        payload["name"],
        kind=payload.get("kind", "http"),
        endpoint=payload.get("endpoint"),
        manifest=payload.get("manifest", {}),
        mint_key=payload.get("mint_key", False),
    )


@app.post("/invoke")
async def invoke(payload: dict = Body(...), authorization: Optional[str] = Header(None)):
    rt = await _authed_runtime(authorization)
    try:
        return await rt.brain.bus.invoke(
            payload["name"], payload.get("action", ""), payload.get("args", {})
        )
    except KeyError as e:
        raise HTTPException(404, str(e))


@app.post("/ingest")
async def ingest(payload: dict = Body(...), authorization: Optional[str] = Header(None)):
    subject = await _principal(authorization)
    rt = await _runtime_for(subject)
    if "modality" in payload:                  # envelope -> multimodal front door
        m = await ingest_signal(               # (reflex fast path included)
            rt.brain,
            modality=payload["modality"],
            device=payload.get("device", "unknown"),
            text=payload.get("text"),
            data=payload.get("data"),
            speaker=payload.get("speaker"),
            session=payload.get("session"),
            confidence=payload.get("confidence"),
            subject=subject,                   # bound owner, not self-reported
            salience=payload.get("salience", 0.5),
            idem=payload.get("idem"),
            tags=payload.get("tags"),
            reflex=rt.reflex,
        )
        return {"ok": True, "memory_id": m.id}
    try:
        return await rt.brain.ingest(payload)  # binds subject = authenticated owner
    except PermissionError as e:
        raise HTTPException(403, str(e))


@app.post("/confirm/{pending_id}")
async def confirm(pending_id: int, approve: bool = True,
                  authorization: Optional[str] = Header(None)):
    rt = await _authed_runtime(authorization)
    return await confirm_pending(rt.brain, pending_id, approve=approve)


@app.post("/tick")
async def tick(authorization: Optional[str] = Header(None)):
    rt = await _authed_runtime(authorization)
    return await rt.brain.tick()


# --------------------------------------------------------------------------- #
# the live wire: one WebSocket = one device, both directions, all the time
# --------------------------------------------------------------------------- #
@app.websocket("/channel/{device}")
async def channel(ws: WebSocket, device: str):
    # authenticate the subject (query token; open auth ignores it) ...
    subject = await _auth.subject_for(ws.query_params.get("token")) if _auth else None
    if subject is None:
        await ws.close(code=1008)                     # policy violation
        return
    # ... and verify the device handshake key if this device was registered
    if not await authorize_capability(_store, f"device:{device}",
                                      ws.query_params.get("key")):
        await ws.close(code=1008)
        return

    rt = await _runtime_for(subject)
    await ws.accept()

    async def send(payload: dict) -> None:
        await ws.send_json(payload)

    delivered = await rt.channels.attach(device, send)   # flush the offline backlog
    await ws.send_json({"type": "hello", "device": device, "backlog": delivered})
    try:
        while True:
            frame = await ws.receive_json()
            m = await ingest_signal(
                rt.brain,
                modality=frame.get("modality", "asr"),
                device=device,
                text=frame.get("text"),
                data=frame.get("data"),
                speaker=frame.get("speaker"),
                session=frame.get("session"),
                confidence=frame.get("confidence"),
                subject=subject,
                salience=frame.get("salience", 0.5),
                idem=frame.get("idem"),
                tags=frame.get("tags"),
                reflex=rt.reflex,
            )
            await ws.send_json({"type": "ack", "memory_id": m.id})
    except WebSocketDisconnect:
        rt.channels.detach(device)
