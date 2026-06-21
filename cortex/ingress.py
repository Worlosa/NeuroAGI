"""
ingress.py — the multimodal front door: ONE envelope, many devices.

ASR is only the FIRST modality. A camera, a health band, or any future
hardware feeds the SAME pipeline: every raw signal becomes one kind="inbox"
memory wearing a standard ENVELOPE, and a per-modality PERCEIVER turns it into
real memories (or drops it as noise). Downstream layers (hypothesis, sleep,
policy) never care which hardware a memory came from.

The envelope — the only contract between hardware and brain:

    body = {
      "modality":   "asr" | "vision" | "sensor:<type>" | ...,
      "device":     which hardware sent it (e.g. "recorder-01"),
      "text":       human-readable payload (transcript / caption), or None,
      "data":       structured payload (sensor readings), or None,
      "speaker":    who spoke / who is in frame (optional),
      "session":    recording/conversation session id (optional),
      "confidence": upstream model confidence 0..1 (optional),
      "at":         event time (mirrored into happened_at),
      "attempts":   pump bookkeeping (added on failure),
    }
    tags = ["modality:<m>", "device:<d>"] (+ "speaker:<who>" when known)

Perceivers resolve most-specific-first: "sensor:hr" -> "sensor" -> "*".
The pump processes the inbox in EVENT-TIME order (ASR context is sequential),
isolates failures per item, retries a failing item up to `max_attempts`, then
moves it to kind="deadletter" — one poisoned signal never wedges perception
and never retries forever.

Zero dependencies, pure addition: inbox/deadletter are just memories, the
pump is just a watcher. The kernel is untouched.
"""
from __future__ import annotations

from typing import Awaitable, Callable, Optional

from brain.store import now

# A perceiver consumes one inbox memory: async (brain, memory) -> None.
# Raising = "could not process" (the pump retries, then deadletters).
# Returning without filing anything = "noise, drop it".
Perceiver = Callable[[object, object], Awaitable[None]]


async def ingest_signal(
    brain,
    *,
    modality: str,
    device: str,
    text: Optional[str] = None,
    data: Optional[dict] = None,
    speaker: Optional[str] = None,
    session: Optional[str] = None,
    confidence: Optional[float] = None,
    subject: Optional[str] = None,
    salience: float = 0.5,
    idem: Optional[str] = None,
    tags: Optional[list[str]] = None,
    t: Optional[float] = None,
    reflex=None,
):
    """Drop one raw hardware signal into the inbox, wearing the envelope.

    This is the single ingress for EVERY modality — a recorder pen, smart
    glasses and a heart-rate band all call this (directly or via POST /ingest
    with the same body). Returns the inbox Memory.

    `reflex` (optional, a cortex.Reflex): the FAST path. The envelope is fed
    through the reflex rules synchronously, right here at the front door —
    a critical signal acts in this very call instead of waiting for the next
    tick. The signal still lands in the inbox for the slow path either way.
    """
    at = t if t is not None else now()
    body = {
        "modality": modality, "device": device,
        "text": text, "data": data,
        "speaker": speaker, "session": session, "confidence": confidence,
        "at": at,
    }
    base_tags = [f"modality:{modality}", f"device:{device}"]
    if speaker:
        base_tags.append(f"speaker:{speaker}")
    out = await brain.bus.ingest({
        "subject": subject or brain.subject,
        "kind": "inbox",
        "body": body,
        "tags": base_tags + (tags or []),
        "source": device,
        "salience": salience,
        "idem": idem,
    })
    m = await brain.store.get(out["memory_id"])
    if t is not None:                      # pin to event time (sim or device clock)
        m.happened_at = m.created_at = m.last_seen_at = t
        await brain.store.update(m)
    if reflex is not None:                 # fast path: react NOW, don't wait for tick
        await reflex.feed(body, t=t)
    return m


async def file_memory(brain, body: dict, *, kind: str = "observation",
                      salience: float = 0.5, tags: Optional[list[str]] = None,
                      audience: Optional[list[str]] = None, source: str = "perceiver",
                      t: Optional[float] = None):
    """Helper for perceivers: file a distilled memory, pinned to event time."""
    m = await brain.remember(
        body, kind=kind, salience=salience, tags=tags or [],
        audience=audience or [], source=source,
        happened_at=t if t is not None else None,
    )
    if t is not None:
        m.created_at = m.last_seen_at = t
        await brain.store.update(m)
    return m


def archive_perceiver(*, kind: str = "observation", salience: float = 0.5,
                      extra_tags: Optional[list[str]] = None) -> Perceiver:
    """The simplest perceiver: refile the envelope as-is (text or data)."""
    async def perceive(brain, m) -> None:
        body = m.body
        text = body.get("text") or str(body.get("data"))
        await file_memory(
            brain,
            {"text": text, "modality": body.get("modality"), "device": body.get("device")},
            kind=kind, salience=salience,
            tags=sorted(set(m.tags) | set(extra_tags or [])),
            source=body.get("device", m.source),
            t=body.get("at", m.happened_at),
        )
    return perceive


def _envelope_args(body: dict) -> dict:
    """Default payload handed to a modal agent: the human/structured parts."""
    return {k: body.get(k) for k in
            ("text", "data", "device", "speaker", "session", "confidence")}


def _agent_result(result) -> Optional[dict]:
    """Normalise a modal agent's reply to {"text", kind?, salience?, tags?} or None.

    Accepts a plain dict ({"text": ...}), an A2A/bus envelope ({"ok", "result": {...}}),
    or a bare string. Returns None to mean "the agent found nothing -> drop as noise".
    """
    if result is None:
        return None
    if isinstance(result, str):
        return {"text": result}
    if isinstance(result, dict):
        if result.get("text"):
            return result
        inner = result.get("result")
        if isinstance(inner, dict) and inner.get("text"):
            return inner
        if isinstance(inner, str) and inner:
            return {"text": inner}
    return None


def agent_perceiver(
    capability: str, action: str = "perceive", *, kind: str = "observation",
    salience: float = 0.5, source: Optional[str] = None,
    build_args: Optional[Callable[[dict], dict]] = None,
    extract: Optional[Callable[[object], Optional[dict]]] = None,
    extra_tags: Optional[list[str]] = None,
) -> Perceiver:
    """A perceiver that delegates the heavy modal work to a REGISTERED agent (P2-1).

    The ASR/TTS/vision model never enters the kernel: it is a capability on the bus
    (kind="a2a" across companies, or "local"/"http"/"mcp") reached only through
    `bus.invoke`. For each inbox envelope this calls the agent with the envelope's
    payload and files whatever text it returns as a distilled memory — so adding a
    real speech or vision model is one `bus.register` + one `ingress.register`,
    with nothing in brain/ touched.

    The model is reached the same way regardless of transport, so a fake local
    stand-in and a real cross-company A2A agent are wired identically. Agent/network
    errors propagate, so the pump's retry -> deadletter handles a flaky model like
    any other failure.
    """
    async def perceive(brain, m) -> None:
        body = m.body
        args = (build_args or _envelope_args)(body)
        result = await brain.bus.invoke(capability, action, args)
        out = (extract or _agent_result)(result)
        if not out:                                    # agent found nothing -> noise
            return
        await file_memory(
            brain,
            {"text": out["text"], "modality": body.get("modality"),
             "device": body.get("device")},
            kind=out.get("kind", kind),
            salience=out.get("salience", salience),
            tags=sorted(set(m.tags) | set(out.get("tags", [])) | set(extra_tags or [])),
            source=source or capability,
            t=body.get("at", m.happened_at),
        )
    return perceive


def make_sensor_perceiver(summarize, *, source: Optional[str] = None) -> Perceiver:
    """Wrap a pure rule `summarize(body) -> None | dict` into a perceiver.

    Sensors rarely need an LLM: a threshold rule decides. Return None to drop
    the reading as uninteresting; return {"text", "kind"?, "salience"?, "tags"?}
    to file a distilled observation.
    """
    async def perceive(brain, m) -> None:
        out = summarize(m.body)
        if not out:
            return                                     # normal reading -> noise
        await file_memory(
            brain,
            {"text": out["text"], "modality": m.body.get("modality"),
             "device": m.body.get("device")},
            kind=out.get("kind", "observation"),
            salience=out.get("salience", 0.5),
            tags=sorted(set(m.tags) | set(out.get("tags", []))),
            source=source or m.body.get("device", "sensor"),
            t=m.body.get("at", m.happened_at),
        )
    return perceive


class Ingress:
    """The inbox pump: route each raw signal to its modality's perceiver.

    register("asr", ...) / register("sensor", ...) / register("*", fallback).
    install() mounts the pump as a heartbeat watcher; everything else is the
    standard loop: ingest writes inbox -> tick pumps it -> perceivers file
    distilled memories -> consumed raws are forgotten.
    """

    def __init__(self, brain, *, clock: Optional[object] = None,
                 max_attempts: int = 3, batch: int = 50) -> None:
        self.brain = brain
        self.clock = clock
        self.max_attempts = max_attempts
        self.batch = batch
        self._perceivers: dict[str, Perceiver] = {}

    def register(self, modality: str, perceiver: Perceiver) -> None:
        self._perceivers[modality] = perceiver

    def _resolve(self, modality: str) -> Optional[Perceiver]:
        if modality in self._perceivers:
            return self._perceivers[modality]
        if ":" in modality:                            # "sensor:hr" -> "sensor"
            family = modality.split(":", 1)[0]
            if family in self._perceivers:
                return self._perceivers[family]
        return self._perceivers.get("*")

    def install(self):
        @self.brain.watch
        async def ingress_pump(b) -> None:
            await self.pump(b)
        return ingress_pump

    async def pump(self, b) -> None:
        t = self.clock() if self.clock is not None else None
        rows = await b.recall(kind="inbox", limit=self.batch,
                              reinforce_on_recall=False, t=t)
        # ASR (and life) is sequential: always perceive in event-time order.
        rows.sort(key=lambda m: (m.body.get("at", m.happened_at), m.id))
        for m in rows:
            modality = m.body.get("modality") or "*"
            perceiver = self._resolve(modality)
            if perceiver is None:
                await self._deadletter(b, m, f"no perceiver for modality '{modality}'")
                continue
            try:
                await perceiver(b, m)
            except Exception as e:                     # isolate per item, keep pumping
                attempts = m.body.get("attempts", 0) + 1
                m.body["attempts"] = attempts
                if attempts >= self.max_attempts:
                    await self._deadletter(b, m, f"{type(e).__name__}: {e}")
                else:
                    await b.store.update(m)            # retry on a later tick
                continue
            await b.forget(m.id)                       # consumed -> drop the raw

    async def _deadletter(self, b, m, reason: str) -> None:
        t = m.body.get("at", m.happened_at)
        await file_memory(
            b, {**m.body, "error": reason}, kind="deadletter",
            salience=0.35, tags=sorted(set(m.tags) | {"deadletter"}),
            source=m.source, t=t,
        )
        await b.forget(m.id)
