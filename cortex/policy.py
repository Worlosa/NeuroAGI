"""
policy.py — the intervention gate: WHEN the brain may speak up.

Watchers decide WHAT deserves proactive action; this gate decides WHETHER NOW
is the time. Proactive intervention is the product's trust lifeline — without
one shared throttle, every watcher rations itself and the user gets nagged.
Route every user-facing proactive invoke through the gate:

    gate = PolicyGate(brain, quiet=(22, 8), daily_budget=5, clock=clk)
    await gate.install()
    await gate.invoke("notify", "send", {...}, importance=0.9)

Four checks, in order:

  importance    below `min_importance` -> dropped (logged, fades fast);
                at or above `urgent_at` -> URGENT: bypasses quiet hours,
                cooldown AND budget (a heart-rate alarm must not wait for
                morning). Urgent fires are still logged (reason="urgent")
                and still count toward the daily budget — they were real
                interruptions.
  quiet hours   DEFERRED, not dropped: the gate writes a one-shot
                kind="schedule" entry targeting ITSELF ("policy.invoke"), so
                the existing scheduler re-enters the gate when quiet ends —
                and budget/cooldown are re-checked at that future moment.
                (Reuses the schedule contract; no new machinery.)
  cooldown      the same dedup_key within `cooldown` seconds -> blocked.
  daily budget  at most `daily_budget` interventions per (anchored) day.

Every decision is logged as a kind="policy" memory: the budget/cooldown state
IS memories — it survives restarts and decays away on its own.

High-side-effect actions (real-world cost — ordering tickets, sending money):
mark them in the capability manifest as {"confirm": true}. Routers (e.g. the
triage dispatch tool) then file a kind="pending_action" memory INSTEAD of
invoking, and `confirm_pending()` executes it only after the user explicitly
agrees. Prompt discipline alone is not a guardrail; this is.
"""
from __future__ import annotations

from typing import Optional

from brain.store import now

from .scheduler import schedule

DAY = 86400.0


class PolicyGate:
    def __init__(self, brain, *, quiet: Optional[tuple] = (22.0, 8.0),
                 daily_budget: int = 5, min_importance: float = 0.3,
                 urgent_at: float = 0.95,
                 cooldown: float = 1800.0, clock: Optional[object] = None,
                 day_anchor: float = 0.0, name: str = "policy") -> None:
        self.brain = brain
        self.quiet = quiet
        self.daily_budget = daily_budget
        self.min_importance = min_importance
        self.urgent_at = urgent_at
        self.cooldown = cooldown
        self.clock = clock
        self.day_anchor = day_anchor          # epoch where local hour == 0
        self.name = name

    async def install(self) -> dict:
        """Register the gate itself as an internal capability, so a deferred
        intervention re-enters the gate (via the scheduler) instead of
        bypassing it."""
        async def handler(action: str, args: dict) -> dict:
            if action != "invoke":
                return {"ok": False, "error": f"policy does not support {action}"}
            return await self.invoke(
                args["cap"], args.get("action", "run"), args.get("args"),
                importance=args.get("importance", 0.6),
                dedup_key=args.get("dedup_key"),
            )
        return await self.brain.bus.register(
            self.name, kind="local", handler=handler,
            manifest={"description": "intervention policy gate", "internal": True,
                      "actions": {"invoke": {}}})

    # -- the gate ------------------------------------------------------------- #
    async def invoke(self, cap: str, action: str, args: Optional[dict] = None,
                     *, importance: float = 0.6, dedup_key: Optional[str] = None) -> dict:
        t = self.clock() if self.clock is not None else now()
        key = dedup_key or f"{cap}.{action}"

        if importance < self.min_importance:
            await self._log(t, False, "importance", cap, action, key, importance)
            return {"ok": False, "blocked": "importance"}

        if importance >= self.urgent_at:       # an emergency does not wait for morning
            result = await self.brain.bus.invoke(cap, action, args or {})
            await self._log(t, True, "urgent", cap, action, key, importance)
            return {"ok": True, "urgent": True, "result": result}

        if self.quiet and self._in_quiet(t):
            return await self._defer(t, cap, action, args, importance, key)

        logs = await self.brain.recall(kind="policy", limit=200,
                                       reinforce_on_recall=False, t=t)
        allowed = [l for l in logs if l.body.get("allowed")]

        last_same = max((l.happened_at for l in allowed if l.body.get("key") == key),
                        default=None)
        if last_same is not None and (t - last_same) < self.cooldown:
            await self._log(t, False, "cooldown", cap, action, key, importance)
            return {"ok": False, "blocked": "cooldown", "retry_at": last_same + self.cooldown}

        day0 = t - ((t - self.day_anchor) % DAY)
        if sum(1 for l in allowed if l.happened_at >= day0) >= self.daily_budget:
            await self._log(t, False, "budget", cap, action, key, importance)
            return {"ok": False, "blocked": "budget", "retry_at": day0 + DAY}

        result = await self.brain.bus.invoke(cap, action, args or {})
        await self._log(t, True, "ok", cap, action, key, importance)
        return {"ok": True, "result": result}

    # -- internals -------------------------------------------------------------- #
    def _hour(self, t: float) -> float:
        return ((t - self.day_anchor) % DAY) / 3600.0

    def _in_quiet(self, t: float) -> bool:
        start, end = self.quiet
        h = self._hour(t)
        return (h >= start or h < end) if start > end else (start <= h < end)

    def _quiet_end(self, t: float) -> float:
        start, end = self.quiet
        h = self._hour(t)
        day0 = t - ((t - self.day_anchor) % DAY)
        if start > end and h >= start:                 # tonight -> tomorrow morning
            return day0 + DAY + end * 3600.0
        return day0 + end * 3600.0

    async def _defer(self, t, cap, action, args, importance, key) -> dict:
        pending = await self.brain.recall(kind="schedule", limit=100,
                                          reinforce_on_recall=False, t=t)
        for s in pending:                              # don't stack duplicate deferrals
            if (s.body.get("cap") == self.name and not s.body.get("fired")
                    and s.body.get("args", {}).get("dedup_key") == key):
                await self._log(t, False, "quiet:already-deferred", cap, action, key, importance)
                return {"ok": False, "deferred_until": s.body.get("at"), "schedule_id": s.id}
        until = self._quiet_end(t)
        m = await schedule(self.brain, self.name, action="invoke",
                           args={"cap": cap, "action": action, "args": args or {},
                                 "importance": importance, "dedup_key": key},
                           at=until, t=t)
        await self._log(t, False, "quiet:deferred", cap, action, key, importance)
        return {"ok": False, "deferred_until": until, "schedule_id": m.id}

    async def _log(self, t, allowed: bool, reason: str, cap, action, key, importance) -> None:
        m = await self.brain.remember(
            {"allowed": allowed, "reason": reason, "cap": cap, "action": action,
             "key": key, "importance": importance},
            kind="policy", salience=0.25 if allowed else 0.15,
            source="policy", tags=["policy"], happened_at=t,
        )
        m.created_at = m.last_seen_at = t
        await self.brain.store.update(m)


# --------------------------------------------------------------------------- #
# explicit consent for high-side-effect actions
# --------------------------------------------------------------------------- #
async def file_pending_action(brain, cap: str, action: str, args: dict, *,
                              reason: str = "", source: str = "router",
                              t: Optional[float] = None):
    """File a high-side-effect dispatch as kind="pending_action" instead of
    executing it. Returns the pending Memory; confirm_pending() executes it."""
    at = t if t is not None else now()
    m = await brain.remember(
        {"capability": cap, "action": action, "args": args,
         "reason": reason, "resolved": None},
        kind="pending_action", salience=0.85, source=source,
        tags=["pending_action", f"cap:{cap}"], happened_at=at,
    )
    if t is not None:
        m.created_at = m.last_seen_at = t
        await brain.store.update(m)
    return m


async def confirm_pending(brain, pending_id: int, *, approve: bool = True,
                          t: Optional[float] = None) -> dict:
    """Execute (or cancel) a pending action AFTER the user explicitly decided.

    The resolved pending memory is soft-forgotten — the audit trail stays."""
    m = await brain.store.get(pending_id)
    if m is None or m.kind != "pending_action" or m.body.get("resolved"):
        return {"ok": False, "error": f"no unresolved pending_action {pending_id}"}
    if not approve:
        m.body["resolved"] = "cancelled"
        await brain.store.update(m)
        await brain.forget(pending_id)
        return {"ok": False, "cancelled": True}
    result = await brain.bus.invoke(m.body["capability"], m.body["action"],
                                    m.body.get("args", {}))
    m.body["resolved"] = "approved"
    await brain.store.update(m)
    await brain.forget(pending_id)
    return {"ok": True, "result": result}
