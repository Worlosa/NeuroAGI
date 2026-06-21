"""
extension.py — the LLM bundle as a server extension (BRAIN_EXTENSIONS module).

brain/server.py assembles the zero-dep full-duplex runtime and then loads the
modules named in BRAIN_EXTENSIONS, each exposing `async def setup(rt)`. This is
that module for the pyagent LLM layer: point the server at it and a deployed
brain gains real perception and real sleep — no server code changes:

    export BRAIN_EXTENSIONS=integrations.pyagent.extension
    export PYAGENT_CONFIG=~/workspace/pyagent/config.yaml   # llm: base_url/key/model
    uvicorn brain.server:app

What it plugs in (all additive, on the Runtime handle):

  perception   the LLM triage agent replaces the archive-as-is "*" perceiver;
               its direct replies are spoken back over rt.channels (the device
               that sent the envelope hears the answer).
  hypotheses   a HypothesisEngine watcher mines needs from repetition.
  sleep        register_sleep_capability + a nightly kind="schedule" entry at
               BRAIN_SLEEP_HOUR (local, default 3am): induce hypotheses from
               the day's raws, then consolidate them into one digest.

Bridging note: the server already runs an event loop, so instead of the
background-thread AsyncBridge we use a _LoopBridge onto the SERVER loop. Sync
agent code always runs in executor threads (agent_capability/runtime do this),
so bridge.run() marshals back to the loop without deadlock. The sync wiring
below itself runs in an executor for the same reason.
"""
from __future__ import annotations

import asyncio
import os
import time
from typing import Any, Awaitable

from cortex import HypothesisEngine

from .induction import make_sleep_induction
from .llm_config import load_llm
from .runtime import make_triage_perceiver, register_sleep_capability, schedule
from .triage import build_triage_agent

DAY = 86400.0


class _LoopBridge:
    """AsyncBridge-compatible shim that reuses an existing event loop."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        return self._loop

    def run(self, coro: Awaitable[Any]) -> Any:
        # only ever called from executor threads, never from the loop thread
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result()


def _next_local_hour(hour: int) -> float:
    lt = time.localtime()
    target = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hour, 0, 0,
                          0, 0, -1))
    return target if target > time.time() else target + DAY


async def setup(rt) -> None:
    loop = asyncio.get_running_loop()
    bridge = _LoopBridge(loop)
    llm = load_llm()
    subject = rt.brain.subject

    # perception: LLM triage becomes the fallback perceiver, replying over the wire
    triage = build_triage_agent(rt.brain, bridge, llm, subject=subject)
    rt.ingress.register("*", make_triage_perceiver(triage, say=rt.channels.say))

    # hypotheses: mine needs from repetition on every tick
    engine = HypothesisEngine(rt.brain)
    engine.install()

    # sleep: induce needs, then consolidate the day — every night, local time
    def wire_sleep() -> None:                  # sync (bridge.run inside) -> executor
        induce = make_sleep_induction(rt.brain, bridge, llm, engine,
                                      subject=subject)
        register_sleep_capability(rt.brain, bridge, llm, subject=subject,
                                  induce=induce)
        hour = int(os.environ.get("BRAIN_SLEEP_HOUR", "3"))
        schedule(rt.brain, bridge, "sleep", action="run",
                 at=_next_local_hour(hour), every=DAY)

    await loop.run_in_executor(None, wire_sleep)
