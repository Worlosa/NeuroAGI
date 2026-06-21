"""
A1 — Temporal accumulation: a month of notes, some fade, recall order flips.

User story: Vincent uses his brain as a daily journal. He logs a few high-value
facts and a stream of low-value trivia. Without ever re-opening the trivia, it
should quietly disappear while facts he keeps touching stay sharp — and recall
ranking should reorder over time (a fresh small note can outrank an old big one).

Proves: store-anything + time-based forgetting + use-it-or-lose-it + decay-driven
recall ordering, all on injected time.
"""
import asyncio

from brain import Brain, InMemoryStore, effective_salience
from brain.memory import FLOOR
from _util import NOW, DAY, at, texts


async def run() -> None:
    store = InMemoryStore()
    brain = Brain(store, subject="vincent")
    total_written = 0

    # day 0: one high-value fact, one big note never touched again, 5 trivia
    m_fact = await brain.remember({"text": "allergic to penicillin"}, kind="fact",
                                  salience=0.9, happened_at=NOW)
    await at(store, m_fact, NOW); total_written += 1

    m_bignote = await brain.remember({"text": "moved apartment day 0"}, kind="note",
                                     salience=0.9, happened_at=NOW)
    await at(store, m_bignote, NOW); total_written += 1   # big but never reinforced

    trivia_ids = []
    for i in range(5):
        m = await brain.remember({"text": f"ate snack {i}"}, kind="observation",
                                 salience=0.2, happened_at=NOW)
        await at(store, m, NOW); trivia_ids.append(m.id); total_written += 1

    # day 30: recall the fact (reinforces it) and drop a small fresh note
    t30 = NOW + 30 * DAY
    reinforced = await brain.recall(query="penicillin", t=t30)          # reinforces m_fact
    assert texts(reinforced) == ["allergic to penicillin"]
    assert (await store.get(m_fact.id)).last_seen_at == t30, "recall must reinforce last_seen"

    m_small = await brain.remember({"text": "parked on level 3"}, kind="note",
                                   salience=0.4, happened_at=t30)
    await at(store, m_small, t30); total_written += 1

    # the forgetting sweep for this owner
    forgotten = await brain.memories.decay_sweep("vincent", t=t30)
    assert forgotten >= 5, f"expected the 5 stale trivia forgotten, got {forgotten}"
    assert (await store.get(trivia_ids[0])).forgotten_at is not None

    # what's left, ranked by effective (time-decayed) salience
    hits = await brain.recall(t=t30, reinforce_on_recall=False)
    t = texts(hits)
    assert "allergic to penicillin" in t and "parked on level 3" in t
    assert all(m.forgotten_at is None for m in hits)            # forgotten excluded
    assert all(effective_salience(m, t30) >= FLOOR for m in hits)
    assert not any("ate snack" in (x or "") for x in t)         # trivia gone

    # ORDERING FLIP: fresh fact (eff 0.9) > fresh small note (0.4) > old big note
    # (eff 0.9*exp(-ln2/14*30) ≈ 0.204). Raw salience would have put the big note first.
    i_fact = t.index("allergic to penicillin")
    i_small = t.index("parked on level 3")
    i_big = t.index("moved apartment day 0")
    assert i_fact < i_small < i_big, f"recall must rank by decayed salience, got {t}"

    # day 60: the big note (never reinforced) crosses FLOOR and is forgotten;
    # the fact (reinforced at day 30) survives.
    t60 = NOW + 60 * DAY
    await brain.memories.decay_sweep("vincent", t=t60)
    survivors = await brain.recall(t=t60, reinforce_on_recall=False)
    st = texts(survivors)
    assert "allergic to penicillin" in st
    assert "moved apartment day 0" not in st
    assert len(survivors) < total_written, "most accumulated memories should have faded"

    print(f"A1 OK — temporal accumulation: {forgotten}+ forgotten, recall reorders by decay")


if __name__ == "__main__":
    asyncio.run(run())
