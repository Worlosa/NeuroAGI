"""
reflex.py — the spinal reflex: act in MILLISECONDS, at the ingress, before tick.

The pump (ingress.py) is the brain's SLOW path: signals wait in the inbox for
the next heartbeat, then a perceiver (maybe an LLM) thinks about them. That is
right for almost everything — and wrong for "heart rate 178" or an ASR frame
that contains "救命". A full-duplex brain needs a FAST path that reacts the
moment a critical signal arrives, without waiting for tick and without an LLM.

This is that path. A reflex RULE is a pure, deterministic predicate over the
ingress envelope (the same envelope ingress.py defines — nothing new to learn):

    reflex = Reflex(brain, gate=gate, channels=channels)
    reflex.rule("sensor:hr", lambda body: {
        "say": "心率 178，请立刻坐下休息",          # direct reply, pushed now
        "cap": "alert", "action": "page",          # and/or invoke a capability
        "args": {"hr": body["data"]["hr"]},
        "importance": 0.97,                        # >= gate.urgent_at -> bypasses
    } if (body.get("data") or {}).get("hr", 0) >= 160 else None)

Wire it into the front door: ingest_signal(..., reflex=reflex) — the envelope
still lands in the inbox for the slow path (memory, hypothesis, sleep), but the
reflex fires FIRST, synchronously, on the ingest call itself.

Discipline, because a reflex that misfires every second destroys trust:

  refractory   after a rule fires, the same dedup key is suppressed for
               `refractory` seconds (default 5 min). The suppression state is
               kind="reflex" memories — it survives restarts and decays away,
               the same trick policy.py uses.
  gate         when a PolicyGate is given, capability invokes go THROUGH it
               with the rule's importance — an urgent reflex (importance >=
               gate.urgent_at) bypasses quiet hours/budget/cooldown, a merely
               eager one still queues politely.
  audit        every fire is a kind="reflex" memory: what fired, why, what it
               did. The brain remembers its own reflexes.

Zero dependencies, pure addition: rules are plain functions, state is memories,
the kernel is untouched.
"""
from __future__ import annotations

from typing import Callable, Optional

from brain.store import now

from .channel import file_outbox

# A reflex rule: sync, deterministic, body -> None (no reaction) or a decision:
#   {"say": str?, "device": str?,            direct reply (None device = sender)
#    "cap": str?, "action": str?, "args": dict?,   capability invoke
#    "importance": float?, "key": str?}      urgency + refractory dedup key
Rule = Callable[[dict], Optional[dict]]


class Reflex:
    def __init__(self, brain, *, gate=None, channels=None,
                 refractory: float = 300.0, clock: Optional[object] = None) -> None:
        self.brain = brain
        self.gate = gate                      # cortex.PolicyGate (optional)
        self.channels = channels              # cortex.Channels (optional)
        self.refractory = refractory
        self.clock = clock
        self._rules: list[tuple[str, Rule]] = []

    def rule(self, modality: str, fn: Rule) -> Rule:
        """Watch a modality ("sensor:hr", "sensor", "asr", or "*" for all)."""
        self._rules.append((modality, fn))
        return fn

    # -- the fast path: called AT the ingress, not on tick -------------------- #
    async def feed(self, body: dict, *, t: Optional[float] = None) -> list[dict]:
        """Evaluate one envelope against every matching rule. Returns the fires."""
        t = t if t is not None else (self.clock() if self.clock is not None else now())
        modality = body.get("modality") or "*"
        fired: list[dict] = []
        for pattern, fn in self._rules:
            if not _matches(pattern, modality):
                continue
            try:
                decision = fn(body)
            except Exception:                  # a broken rule never blocks ingress
                continue
            if not decision:
                continue
            key = decision.get("key") or f"{pattern}:{decision.get('cap') or 'say'}"
            if await self._suppressed(key, t):
                continue
            fired.append(await self._fire(body, decision, key, t))
        return fired

    # -- internals ------------------------------------------------------------- #
    async def _suppressed(self, key: str, t: float) -> bool:
        logs = await self.brain.recall(kind="reflex", limit=100,
                                       reinforce_on_recall=False, t=t)
        last = max((l.happened_at for l in logs if l.body.get("key") == key),
                   default=None)
        return last is not None and (t - last) < self.refractory

    async def _fire(self, body: dict, decision: dict, key: str, t: float) -> dict:
        importance = decision.get("importance", 0.95)
        outcome: dict = {"key": key, "importance": importance}

        say = decision.get("say")
        if say:
            device = decision.get("device", body.get("device"))
            if self.channels is not None:
                out = await self.channels.say(say, device=device,
                                              importance=importance, t=t)
            else:                              # no live registry: queue for delivery
                m = await file_outbox(self.brain, say, device=device,
                                      importance=importance, source="reflex", t=t)
                out = {"queued": m.id}
            outcome["say"] = out

        cap = decision.get("cap")
        if cap:
            action = decision.get("action", "run")
            args = decision.get("args", {})
            try:
                if self.gate is not None:
                    outcome["invoke"] = await self.gate.invoke(
                        cap, action, args, importance=importance, dedup_key=key)
                else:
                    outcome["invoke"] = await self.brain.bus.invoke(cap, action, args)
            except Exception as e:             # reflex must never break ingress
                outcome["invoke"] = {"ok": False, "error": str(e)}

        log = await self.brain.remember(
            {"key": key, "modality": body.get("modality"), "device": body.get("device"),
             "decision": {k: v for k, v in decision.items() if k != "args"},
             "outcome": {k: v for k, v in outcome.items() if k != "importance"}},
            kind="reflex", salience=0.6, source="reflex",
            tags=["reflex", f"modality:{body.get('modality')}"], happened_at=t,
        )
        log.created_at = log.last_seen_at = t
        await self.brain.store.update(log)
        outcome["log_id"] = log.id
        return outcome


def _matches(pattern: str, modality: str) -> bool:
    if pattern == "*" or pattern == modality:
        return True
    # family pattern: "sensor" matches "sensor:hr"
    return ":" in modality and modality.split(":", 1)[0] == pattern
