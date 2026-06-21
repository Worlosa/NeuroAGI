"""
scheduler.py — run kind="schedule" entries when their time has come.

A schedule is just a memory (same pattern as todo): {"cap", "action", "args",
"every"?, "at"?, "last_run", "fired"}. The watcher fires due entries on each
tick. The mechanics live HERE (zero-dep — a sensor host must not need an LLM
framework to schedule things); integrations/pyagent/runtime.py wraps these
for sync hosts and keeps its original API.

The schedule body is a CONTRACT other layers reuse: policy.py defers a
quiet-hours intervention by writing a one-shot entry targeting itself.
"""
from __future__ import annotations

from typing import Optional

from brain.store import now


async def schedule(brain, cap: str, *, action: str = "run",
                   every: Optional[float] = None, at: Optional[float] = None,
                   args: Optional[dict] = None, t: Optional[float] = None):
    """Add a recurring (`every` seconds) or one-shot (`at` epoch) job.

    Combine them: `at` = first fire, `every` = repeat after that. `last_run`
    anchors to now so a pure-`every` job first fires one period from
    registration, never immediately. Returns the schedule Memory.
    """
    anchor = t if t is not None else now()
    body = {"cap": cap, "action": action, "args": args or {},
            "every": every, "at": at, "last_run": anchor, "fired": False}
    m = await brain.remember(body, kind="schedule", salience=0.95,
                             source="scheduler", tags=["schedule", f"cap:{cap}"],
                             happened_at=anchor)
    if t is not None:
        m.created_at = m.last_seen_at = t
        await brain.store.update(m)
    return m


def install_scheduler(brain, *, clock: Optional[object] = None):
    """A watcher that fires scheduled capabilities when their time has come."""

    @brain.watch
    async def scheduler(b) -> None:
        t = clock() if clock is not None else now()
        rows = await b.recall(kind="schedule", limit=100,
                              reinforce_on_recall=False, t=t)
        for m in rows:
            sc = m.body
            if sc.get("at") is not None and not sc.get("fired"):
                due = t >= sc["at"]
            elif sc.get("every"):
                due = (t - sc.get("last_run", 0.0)) >= sc["every"]
            else:
                due = False
            if not due:
                continue
            try:
                await b.bus.invoke(sc["cap"], sc.get("action", "run"), sc.get("args", {}))
            finally:                              # advance the schedule, keep it alive
                sc["last_run"] = t
                sc["fired"] = True
                m.last_seen_at = t
                await b.store.update(m)

    return scheduler
