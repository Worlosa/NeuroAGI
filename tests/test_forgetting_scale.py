"""
P1-2 FORGETTING SCALE — decay sweep as an indexed set UPDATE, not a Python scan.

The old sweep pulled every live row of a scope into Python and scored each one;
decay_sweep_all looped that PER subject (O(subjects) round-trips on every
heartbeat). Because decay is monotonic in time, a memory crosses FLOOR at a
single instant fixed by (salience, last_seen_at) — `forget_due_at`. Materialising
that crossing time (a STORED generated column in Postgres; computed inline here)
turns "forget the stale" into one indexed range UPDATE:
`set forgotten_at where forget_due_at < t`.

  * the materialised crossing time is the exact analytic inverse of decay
    (effective_salience at forget_due_at == FLOOR)
  * a scope-targeted sweep forgets only that scope's due rows
  * decay_sweep_all forgets every scope's due rows in ONE pass, leaving survivors
  * the sweep is idempotent: a second pass forgets nothing (already-forgotten rows
    are excluded by the partial `where forgotten_at is null` index)
"""
import asyncio

from brain import Brain, InMemoryStore
from brain.memory import FLOOR, effective_salience, forget_due_at
from brain.store import Memory
from _util import NOW, DAY, at

DOOMED, KEPT = 200, 200       # per subject


async def _live(store, subject) -> int:
    return len(await store.query(subject, include_forgotten=False, limit=10_000))


async def seed(brain) -> None:
    # DOOMED: aged 200 days at salience 0.5 -> long past its crossing time by NOW.
    # KEPT:   fresh at salience 0.9 -> crossing time is ~58 days in the future.
    for i in range(DOOMED):
        m = await brain.remember({"text": f"stale {i}"}, salience=0.5, happened_at=NOW)
        await at(brain.store, m, NOW - 200 * DAY)
    for i in range(KEPT):
        m = await brain.remember({"text": f"fresh {i}"}, salience=0.9, happened_at=NOW)
        await at(brain.store, m, NOW)


async def run() -> None:
    # --- the materialised crossing time IS the analytic inverse of decay ----
    for s in (0.9, 0.5, 0.2):
        due = forget_due_at(s, NOW)
        m = Memory(subject="x", salience=s, last_seen_at=NOW)
        assert abs(effective_salience(m, due) - FLOOR) < 1e-9, \
            "forget_due_at must be exactly where effective salience == FLOOR"
    assert forget_due_at(0.5, NOW - 200 * DAY) < NOW    # doomed: already past
    assert forget_due_at(0.9, NOW) > NOW                # kept: crossing is future

    store = InMemoryStore()
    a = Brain(store, subject="a")
    b = Brain(store, subject="b")
    c = Brain(store, subject="c")
    d = Brain(store, subject="d")
    for who in (a, b, c, d):
        await seed(who)
    for who in ("a", "b", "c", "d"):
        assert await _live(store, who) == DOOMED + KEPT     # 400 live each to start

    # --- a SCOPE-TARGETED sweep touches only that scope --------------------
    forgot_d = await d.memories.decay_sweep("d", t=NOW)
    assert forgot_d == DOOMED, f"targeted sweep should forget d's {DOOMED} stale, got {forgot_d}"
    assert await _live(store, "d") == KEPT
    for who in ("a", "b", "c"):
        assert await _live(store, who) == DOOMED + KEPT, "other scopes must be untouched"

    # --- ONE pass forgets every remaining scope's due rows -----------------
    forgot_all = await a.memories.decay_sweep_all(t=NOW)
    assert forgot_all == 3 * DOOMED, f"a+b+c stale = {3 * DOOMED}, got {forgot_all}"
    for who in ("a", "b", "c", "d"):
        assert await _live(store, who) == KEPT              # only the fresh survive
        live_texts = {m.body["text"] for m in await store.query(who, limit=10_000)}
        assert all(t.startswith("fresh") for t in live_texts)

    # --- idempotent: nothing left to forget --------------------------------
    assert await a.memories.decay_sweep_all(t=NOW) == 0
    assert await d.memories.decay_sweep("d", t=NOW) == 0

    print(f"FORGETTING-SCALE OK — crossing time materialised (analytic inverse of decay); "
          f"set-based sweep forgot {forgot_d + forgot_all} stale across 4 scopes, "
          f"survivors intact, idempotent")


if __name__ == "__main__":
    asyncio.run(run())
