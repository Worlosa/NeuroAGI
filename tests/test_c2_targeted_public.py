"""
C2 — Targeted one-to-one share via audience, plus a public ('*') broadcast.

User story: Alice gives Bob (and only Bob) a surprise-party plan, and separately
posts an office-wide notice everyone can see. Carol — not invited — must see the
public notice but never the targeted plan, even though it mentions her by name.

Proves: the two non-space sharing paths — audience=['bob'] (targeted) and
audience=['*'] (public) — and that visibility is governed by `audience`, not body.
"""
import asyncio

from brain import Brain, InMemoryStore
from _util import NOW, texts


async def run() -> None:
    store = InMemoryStore()
    alice = Brain(store, subject="alice")
    bob = Brain(store, subject="bob")
    carol = Brain(store, subject="carol")

    await alice.remember({"text": "surprise party for carol saturday"}, kind="note",
                         salience=0.9, audience=["bob"], happened_at=NOW)     # targeted
    await alice.remember({"text": "office closed friday"}, kind="note",
                         salience=0.9, audience=["*"], happened_at=NOW)       # public
    await alice.remember({"text": "my password hint"}, kind="note",
                         salience=0.9, happened_at=NOW)                       # private

    bob_t = texts(await bob.recall(t=NOW))
    carol_t = texts(await carol.recall(t=NOW))
    alice_t = texts(await alice.recall(t=NOW))

    # Bob sees the targeted plan + the public notice, not the private hint
    assert "surprise party for carol saturday" in bob_t
    assert "office closed friday" in bob_t
    assert "my password hint" not in bob_t

    # Carol sees ONLY the public notice — audience, not content, governs visibility
    assert "office closed friday" in carol_t
    assert "surprise party for carol saturday" not in carol_t
    assert "my password hint" not in carol_t

    # Alice always sees all her own memories regardless of audience
    assert set(alice_t) == {"surprise party for carol saturday",
                            "office closed friday", "my password hint"}

    # '*' is the universal reader: a totally unrelated scope sees only the public one
    assert texts(await store.visible(["dave_unrelated"])) == ["office closed friday"]
    assert "surprise party for carol saturday" in texts(await store.visible(["bob"]))
    assert "surprise party for carol saturday" not in texts(await store.visible(["carol"]))

    print("C2 OK — targeted (audience=[bob]) and public (audience=[*]) sharing, no leaks")


if __name__ == "__main__":
    asyncio.run(run())
