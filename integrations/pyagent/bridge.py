"""
bridge.py — the async/sync bridge between brain (asyncio) and pyagent (sync).

The brain's surface (remember/recall/bus.invoke/...) is async. pyagent's tool
`execute` and `Agent.run` are plain synchronous calls. To let a synchronous
tool drive the async brain WITHOUT "asyncio.run() cannot be called from a
running loop" errors or deadlocks, we run ONE event loop on a background
thread for the brain's whole lifetime, and marshal coroutines onto it.

    bridge = AsyncBridge()
    memory = bridge.run(brain.remember({"text": "..."}))   # blocks, returns result

Why a dedicated loop (not asyncio.run per call):
  - pyagent runs tools in a ThreadPoolExecutor, so several threads may touch the
    brain at once; one serialized loop keeps the in-memory store consistent.
  - a long-lived agent capability (see agent_capability.py) offloads its own
    sync `Agent.run` back onto an executor, so the loop is never blocked waiting
    on a coroutine that itself needs the loop -> no deadlock.
"""
from __future__ import annotations

import asyncio
import threading
from typing import Any, Awaitable


class AsyncBridge:
    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(
            target=self._spin, name="brain-loop", daemon=True
        )
        self._thread.start()

    def _spin(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        return self._loop

    def run(self, coro: Awaitable[Any]) -> Any:
        """Schedule a coroutine on the brain loop and block until it returns."""
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result()

    def close(self) -> None:
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=2)
