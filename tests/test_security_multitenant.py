"""
SECURITY — multi-tenant safety regressions (pins the bugs found in review).

Three holes that adversarial review surfaced, now fixed:
  1. idempotency was GLOBAL — user B reusing user A's idem string silently got
     user A's memory back (data loss + id leak). Now scoped to (subject, idem).
  2. forget()/reinforce() had no ownership check — any caller who guessed the
     sequential integer id could mutate another user's memory. Now gated.
  3. mint_key minted a key that nothing ever verified — anyone could ingest
     AS a registered agent (impersonation). Now ingest from a source whose
     capability minted a key REQUIRES that key; keyless sources are unchanged.

These assertions FAIL on the pre-fix code, so they lock the behavior in.
"""
import asyncio

from brain import Brain, InMemoryStore


async def run() -> None:
    store = InMemoryStore()
    alice = Brain(store, subject="alice")
    bob = Brain(store, subject="bob")

    # 1) idempotency is per-subject: same idem string, two users, two memories
    a = await alice.bus.ingest({"subject": "alice", "body": {"who": "alice"},
                                "idem": "daily-2026-06-09"})
    b = await bob.bus.ingest({"subject": "bob", "body": {"who": "bob"},
                              "idem": "daily-2026-06-09"})
    assert a["memory_id"] != b["memory_id"], "idem must not collide across users"
    mb = await store.get(b["memory_id"])
    assert mb.subject == "bob" and mb.body["who"] == "bob", "B must keep its own payload"
    # but the SAME user re-ingesting the same idem is still idempotent
    a2 = await alice.bus.ingest({"subject": "alice", "body": {"who": "alice"},
                                 "idem": "daily-2026-06-09"})
    assert a2["memory_id"] == a["memory_id"]

    # 2) ownership gate on forget()/reinforce()
    m = await alice.remember({"text": "secret"}, salience=0.5)
    before = (await store.get(m.id)).salience

    assert await bob.forget(m.id) is None, "non-owner forget must be rejected"
    assert (await store.get(m.id)).forgotten_at is None
    assert await bob.reinforce(m.id) is None, "non-owner reinforce must be rejected"
    assert (await store.get(m.id)).salience == before

    # the owner can manage their own memory
    assert await alice.reinforce(m.id) is not None
    assert await alice.forget(m.id) is not None
    assert (await store.get(m.id)).forgotten_at is not None

    # 3) a minted-key capability cannot be impersonated on ingest
    async def scale_handler(action, args):
        return {"ok": True}
    reg = await alice.bus.register("scale", kind="local", handler=scale_handler,
                                   manifest={"actions": {"read": {}}}, mint_key=True)
    for bad in ({}, {"key": "wrong-key"}):
        try:
            await alice.bus.ingest({"subject": "alice", "source": "scale",
                                    "body": {"kg": 70}, **bad})
            assert False, f"ingest as a keyed agent must require the key ({bad})"
        except PermissionError:
            pass
    ok = await alice.bus.ingest({"subject": "alice", "source": "scale",
                                 "body": {"kg": 70}, "key": reg["key"]})
    assert ok["ok"], "the real key must pass"
    # sources that never minted a key are unaffected (no breaking change)
    ok2 = await alice.bus.ingest({"subject": "alice", "source": "user",
                                  "body": {"text": "hi"}})
    assert ok2["ok"]

    print("SECURITY OK — per-subject idempotency + ownership-gated forget/reinforce "
          "+ key-verified agent ingest")


if __name__ == "__main__":
    asyncio.run(run())
