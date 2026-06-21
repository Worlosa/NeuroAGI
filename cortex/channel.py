"""
channel.py — the OUTBOUND half of full duplex: the brain speaks, any time.

Ingress gave every device ONE way in (the envelope). This gives the brain ONE
way out: an utterance is a kind="outbox" memory ("words waiting to be said"),
and a Channels registry delivers it to whichever devices are currently
connected. Everything the brain wants to say — a watcher's nudge, a reflex
alarm, a triage agent's direct reply — funnels through the same two calls:

    say(text, device=...)                       queue + deliver now if connected
    bus.invoke("channel:<device>", "say", ...)  the same, as a capability —
                                                so ANY watcher/gate/agent can
                                                "directly reply" by invoking it

Connection semantics (the part that makes it a product, not a demo):

  attach(device, send)   a live connection (e.g. one WebSocket) registers an
                         async `send(payload) -> None`; the backlog of pending
                         outbox memories for that device is flushed to it
                         immediately — what the brain wanted to say while you
                         were offline arrives on reconnect.
  detach(device)         connection gone. say() keeps WORKING: utterances queue
                         as pending outbox memories. Nothing raises.
  install()              a heartbeat watcher re-flushes pending outbox every
                         tick (belt and braces for delivery races).

An undelivered utterance DECAYS like any memory (salience = importance): a
stale "你心率有点高" from last week quietly stops being worth saying. Delivered
ones are soft-forgotten — sent, kept for audit.

device=None means "whoever is listening": delivered to every connected channel,
queued until ANY channel connects if none is. Zero dependencies: the registry
is a dict, the queue is memories, the kernel is untouched.
"""
from __future__ import annotations

from typing import Awaitable, Callable, Optional

from brain.store import now

# A live connection: async send(payload: dict) -> None. Raising = delivery failed.
Send = Callable[[dict], Awaitable[None]]


async def file_outbox(brain, text: str, *, device: Optional[str] = None,
                      importance: float = 0.6, source: str = "brain",
                      t: Optional[float] = None):
    """Queue one utterance as a pending kind="outbox" memory."""
    at = t if t is not None else now()
    m = await brain.remember(
        {"text": text, "device": device, "status": "pending",
         "importance": importance},
        kind="outbox", salience=max(0.2, min(0.95, importance)), source=source,
        tags=["outbox"] + ([f"device:{device}"] if device else []),
        happened_at=at,
    )
    if t is not None:
        m.created_at = m.last_seen_at = t
        await brain.store.update(m)
    return m


class Channels:
    def __init__(self, brain, *, clock: Optional[object] = None) -> None:
        self.brain = brain
        self.clock = clock
        self._conns: dict[str, Send] = {}

    # -- connection lifecycle -------------------------------------------------- #
    async def attach(self, device: str, send: Send) -> int:
        """A device came online. Registers the duplex capability and flushes
        the backlog. Returns how many queued utterances were delivered."""
        self._conns[device] = send
        await self.brain.bus.register(
            f"channel:{device}", kind="local", handler=self._handler(device),
            manifest={"description": f"direct reply to {device}", "internal": True,
                      "actions": {"say": {}}})
        return await self.flush(device=device)

    def detach(self, device: str) -> None:
        self._conns.pop(device, None)
        # the capability stays registered: invoking it while offline just queues.

    def connected(self) -> list[str]:
        return sorted(self._conns)

    def _handler(self, device: str):
        async def handler(action: str, args: dict) -> dict:
            if action != "say":
                return {"ok": False, "error": f"channel supports 'say', not '{action}'"}
            return await self.say(args.get("text", ""), device=device,
                                  importance=args.get("importance", 0.6))
        return handler

    # -- speaking ---------------------------------------------------------------- #
    async def say(self, text: str, *, device: Optional[str] = None,
                  importance: float = 0.6, source: str = "brain",
                  t: Optional[float] = None) -> dict:
        """Queue an utterance and deliver it right away if a channel is live."""
        t = t if t is not None else (self.clock() if self.clock is not None else now())
        m = await file_outbox(self.brain, text, device=device,
                              importance=importance, source=source, t=t)
        delivered = await self._deliver(m, t)
        return {"ok": True, "outbox_id": m.id, "delivered": delivered}

    async def flush(self, *, device: Optional[str] = None,
                    t: Optional[float] = None) -> int:
        """Deliver every pending utterance that now has a live channel."""
        t = t if t is not None else (self.clock() if self.clock is not None else now())
        rows = await self.brain.recall(kind="outbox", limit=200,
                                       reinforce_on_recall=False, t=t)
        rows = [m for m in rows if m.body.get("status") == "pending"]
        rows.sort(key=lambda m: (m.happened_at, m.id))     # speak in order
        n = 0
        for m in rows:
            target = m.body.get("device")
            if device is not None and target not in (None, device):
                continue
            if await self._deliver(m, t):
                n += 1
        return n

    def install(self):
        """Re-flush on every heartbeat, so nothing stays stuck."""
        @self.brain.watch
        async def outbox_pump(b) -> None:
            await self.flush()
        return outbox_pump

    # -- delivery ----------------------------------------------------------------- #
    async def _deliver(self, m, t: float) -> bool:
        target = m.body.get("device")
        sends = ([self._conns[target]] if target in self._conns
                 else list(self._conns.values()) if target is None else [])
        if not sends:
            return False                                   # stays pending
        payload = {"type": "say", "text": m.body.get("text", ""),
                   "importance": m.body.get("importance", 0.6), "outbox_id": m.id}
        ok = False
        for send in sends:
            try:
                await send(payload)
                ok = True
            except Exception:
                continue                                   # that connection is dying
        if ok:
            m.body["status"] = "sent"
            m.body["sent_at"] = t
            await self.brain.store.update(m)
            await self.brain.forget(m.id)                  # said — keep for audit only
        return ok
