"""
B1 — Two users, fully isolated private data.

User story: Alice and Bob each run their own brain against the SAME store (one
process / one database). Alice keeps a private diary; Bob keeps private work
notes. Neither can ever read the other's private memories.

Proves: multi-user isolation is enforced at the store's visible() boundary, not
just in the Brain wrapper.
"""
import asyncio

from brain import Brain, InMemoryStore
from _util import NOW, texts


async def run() -> None:
    store = InMemoryStore()                     # one shared store
    alice = Brain(store, subject="alice")
    bob = Brain(store, subject="bob")

    await alice.remember({"text": "therapy appt thursday"}, kind="note",
                         salience=0.9, happened_at=NOW)        # default audience = []
    await bob.remember({"text": "salary negotiation prep"}, kind="note",
                       salience=0.9, happened_at=NOW)

    alice_hits = await alice.recall(t=NOW)
    bob_hits = await bob.recall(t=NOW)

    assert texts(alice_hits) == ["therapy appt thursday"]
    assert texts(bob_hits) == ["salary negotiation prep"]

    # isolation is in visible(), not the wrapper:
    assert texts(await store.visible(["alice"])) == ["therapy appt thursday"]
    assert texts(await store.visible(["bob"])) == ["salary negotiation prep"]

    # negative proof: no bob-owned memory ever leaks into alice's recall
    assert all(m.subject == "alice" for m in alice_hits)
    assert all(m.subject == "bob" for m in bob_hits)

    print("B1 OK — two users on one store, private data fully isolated")


if __name__ == "__main__":
    asyncio.run(run())
