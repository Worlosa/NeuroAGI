"""
C1 — A shared SPACE several users read and write together.

User story: Alice, Bob, and Carol are a household. They share a 'family' space
for logistics while keeping private lives private. Anyone can write to the space
and everyone reads it; the space decays on its own clock, independent of any one
person.

Proves: cross-user sharing via a shared-space subject + Brain(reads=[...]),
scope-independent decay, and per-memory salience-driven forgetting within a space.
"""
import asyncio

from brain import Brain, InMemoryStore
from _util import NOW, DAY, at, texts


async def run() -> None:
    store = InMemoryStore()
    alice = Brain(store, subject="alice", reads=["family"])
    bob = Brain(store, subject="bob", reads=["family"])
    carol = Brain(store, subject="carol", reads=["family"])

    # the space is GOVERNED: create it (alice = admin) and admit the writers.
    # Reads stay scope-based (reads=["family"]); writing now needs membership.
    await alice.create_space("family")
    await alice.add_member("family", "bob", "writer")
    await alice.add_member("family", "carol", "writer")

    # writes INTO the shared space (subject = the space id)
    dinner = await alice.remember({"text": "dinner at 7pm"}, subject="family",
                                  kind="note", salience=0.9, happened_at=NOW)
    trash = await bob.remember({"text": "trash out tuesday"}, subject="family",
                               kind="note", salience=0.7, happened_at=NOW)
    # private memories
    await alice.remember({"text": "diary"}, salience=0.9, happened_at=NOW)
    await bob.remember({"text": "work"}, salience=0.9, happened_at=NOW)
    await carol.remember({"text": "gym log"}, salience=0.9, happened_at=NOW)

    # everyone sees both family items + only their own private one
    a = set(texts(await alice.recall(t=NOW)))
    b = set(texts(await bob.recall(t=NOW)))
    c = set(texts(await carol.recall(t=NOW)))
    family = {"dinner at 7pm", "trash out tuesday"}
    assert family <= a and "diary" in a and "work" not in a and "gym log" not in a
    assert family <= b and "work" in b and "diary" not in b
    assert family <= c and "gym log" in c and "diary" not in c

    # scope independence: sweeping 'alice' must NOT touch family-owned memories
    assert await alice.memories.decay_sweep("alice", t=NOW) == 0 or \
        (await store.get(dinner.id)).forgotten_at is None
    assert (await store.get(dinner.id)).forgotten_at is None

    # age the space 56 days; per-memory forgetting: dinner(0.9) survives, trash(0.7) goes
    aged = NOW + 56 * DAY
    await at(store, dinner, NOW); await at(store, trash, NOW)
    forgotten = await alice.memories.decay_sweep("family", t=aged)
    assert forgotten == 1, f"exactly one family memory should cross FLOOR, got {forgotten}"
    assert (await store.get(trash.id)).forgotten_at is not None       # 0.7 forgotten
    assert (await store.get(dinner.id)).forgotten_at is None          # 0.9 survives

    # the forgotten 'trash' memory disappears from EVERYONE's recall
    for who in (alice, bob, carol):
        assert "trash out tuesday" not in texts(await who.recall(t=aged))

    print("C1 OK — shared space: read/write by all, per-memory decay, scope-independent")


if __name__ == "__main__":
    asyncio.run(run())
