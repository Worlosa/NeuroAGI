"""
_util.py — shared helpers for the integration tests.

All tests inject simulated time (never wall-clock) so they are deterministic:
memories are written, their `last_seen_at` is pinned to a chosen timestamp, and
recall/decay are called with an explicit `t=`. That lets us fast-forward days.
"""
from __future__ import annotations

NOW = 1_000_000_000.0          # a fixed "day 0"
DAY = 86400.0


async def at(store, m, ts: float):
    """Pin a memory's last_seen_at to `ts` and persist it. Returns the memory."""
    m.last_seen_at = ts
    await store.update(m)
    return m


def texts(memories) -> list[str]:
    """The body['text'] of each memory, for readable assertions."""
    return [m.body.get("text") for m in memories]
