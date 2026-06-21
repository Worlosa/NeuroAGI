"""
runtime.py — what makes the brain SELF-DRIVING: perception + scheduling as watchers.

The whole system has exactly two triggers:
    ingest(...)   the ONLY ingress (reactive): drop raw info as a kind="inbox" memory.
    tick(now)     the ONLY engine  (proactive): run the watchers below, in order.

A host (brain/server.py's heartbeat, or cron, or a sim harness) only provides the
PULSE (call tick on a timer) and the INGRESS (forward external events to ingest).
It carries NO business logic. Everything cognitive is a watcher on tick:

  install_triage_watcher   perceive: pump the inbox through cortex.Ingress; the
                           LLM triage agent is the fallback ("*") perceiver, and
                           other modalities (sensor rules, vision) can be plugged
                           per-modality on the returned Ingress.
  install_scheduler        schedule: run any kind="schedule" entry whose time has
                           come (mechanics live in cortex/scheduler.py).
  (install_reflection)     reflect:  in consolidate.py — act on accumulated patterns.

The MECHANICS (inbox pump, scheduler) are zero-dep and live in cortex/; this
module only adds the LLM glue and a sync-host-friendly surface. Schedules /
todos / foci are all just memories — no new core mechanism.
"""
from __future__ import annotations

import asyncio
from typing import Optional

from cortex.ingress import Ingress
from cortex.scheduler import install_scheduler as _install_scheduler
from cortex.scheduler import schedule as _schedule

from .bridge import AsyncBridge
from .consolidate import sleep_consolidate

DAY = 86400.0


# --------------------------------------------------------------------------- #
# perception: triage the inbox on every tick
# --------------------------------------------------------------------------- #
def make_triage_perceiver(triage_agent, *, say=None):
    """Wrap a (sync, blocking) triage agent as an async cortex perceiver.

    `say` (optional, e.g. cortex.Channels.say): when given, the agent's final
    reply is spoken back to the device the envelope came from — the direct-
    reply half of full duplex. Without it the reply is discarded (archival
    and dispatch still happened through the agent's tools).
    """

    async def perceive_with_triage(b, m) -> None:
        text = m.body.get("text", "")
        loop = asyncio.get_running_loop()
        # offload the sync agent off the loop so its brain tools don't deadlock
        result = await loop.run_in_executor(None, triage_agent.run, text)
        if say is None:
            return
        content = getattr(result, "content", None) or \
            (result if isinstance(result, str) else None)
        if content:
            await say(content, device=m.body.get("device"), importance=0.5,
                      t=m.body.get("at"))

    return perceive_with_triage


def install_triage_watcher(brain, bridge: AsyncBridge, triage_agent, *,
                           clock: Optional[object] = None,
                           max_attempts: int = 3,
                           ingress: Optional[Ingress] = None) -> Ingress:
    """Mount the inbox pump with the LLM triage agent as fallback perceiver.

    Returns the Ingress so the host can plug per-modality perceivers next to
    the LLM (e.g. a zero-LLM threshold rule for "sensor:hr"):

        ing = install_triage_watcher(brain, bridge, triage)
        ing.register("sensor", make_sensor_perceiver(my_rule))
    """
    ing = ingress or Ingress(brain, clock=clock, max_attempts=max_attempts)
    ing.register("*", make_triage_perceiver(triage_agent))
    ing.install()
    return ing


# --------------------------------------------------------------------------- #
# scheduling: run due kind="schedule" entries on every tick (cortex mechanics)
# --------------------------------------------------------------------------- #
def schedule(brain, bridge: AsyncBridge, cap: str, *, action: str = "run",
             every: Optional[float] = None, at: Optional[float] = None,
             args: Optional[dict] = None, clock: Optional[object] = None) -> dict:
    """Add a recurring/one-shot job as a kind='schedule' memory (sync surface)."""
    t = clock() if clock is not None else None
    m = bridge.run(_schedule(brain, cap, action=action, every=every, at=at,
                             args=args, t=t))
    return {"id": m.id, "cap": cap}


def install_scheduler(brain, bridge: AsyncBridge = None, *,
                      clock: Optional[object] = None) -> None:
    """A watcher that fires scheduled capabilities when their time has come."""
    _install_scheduler(brain, clock=clock)


# --------------------------------------------------------------------------- #
# nightly consolidation, exposed as a schedulable bus capability
# --------------------------------------------------------------------------- #
def register_sleep_capability(brain, bridge: AsyncBridge, llm, *, subject: str,
                              foci: Optional[list] = None,
                              window: float = DAY,
                              clock: Optional[object] = None,
                              induce=None) -> dict:
    """Wrap sleep_consolidate as a bus capability the scheduler can invoke.

    `induce` (optional): a sync callable (t, since) -> dict, run BEFORE the
    digest compression — e.g. make_sleep_induction() proposing need hypotheses
    from the day's raws. Induction must see the raws before consolidation
    forgets them: repetition is the most valuable signal of the day, and the
    digest would otherwise absorb it.
    """
    foci = foci or []

    async def handler(action: str, args: dict) -> dict:
        loop = asyncio.get_running_loop()
        t = clock() if clock is not None else None
        if t is None:
            import time as _time
            t = _time.time()
        rep: dict = {"ok": True}
        if induce is not None:
            rep["induced"] = await loop.run_in_executor(
                None, lambda: induce(t, t - window))
        rep.update(await loop.run_in_executor(
            None, lambda: sleep_consolidate(
                brain, bridge, llm, subject=subject, t=t, since=t - window, foci=foci)))
        return rep

    return bridge.run(brain.bus.register(
        "sleep", kind="local", handler=handler,
        manifest={"description": "nightly memory consolidation", "internal": True,
                  "actions": {"run": {}}}))
