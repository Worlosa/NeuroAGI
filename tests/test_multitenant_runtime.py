"""
P0-2 MULTI-TENANT RUNTIME — one process, one store, N users, no crossing.

The server no longer binds a single BRAIN_SUBJECT. A `Tenancy` registry maps an
authenticated token to that subject's Brain (built once, cached) over one shared
store, and the heartbeat sweeps EVERY active subject rather than one.

  * two tokens resolve to two isolated brains on the same store
  * an unauthenticated token is refused (the edge answers 401)
  * resolving the same subject twice returns the SAME cached brain
  * tick_all / decay_all act across all subjects, not just one
"""
import asyncio

from brain import InMemoryStore
from brain.auth import TokenAuth
from brain.tenancy import Tenancy, Unauthenticated

from _util import DAY, NOW, at


async def run() -> None:
    store = InMemoryStore()
    auth = TokenAuth({"tok-alice": "alice", "tok-bob": "bob"})
    tenancy = Tenancy(store, auth)

    alice = await tenancy.resolve("tok-alice")
    bob = await tenancy.resolve("tok-bob")
    assert alice.subject == "alice" and bob.subject == "bob"

    # same store, fully isolated
    await alice.remember({"text": "alice private"}, idem="x")
    await bob.remember({"text": "bob private"}, idem="x")     # same idem, different owner
    assert [m.body["text"] for m in await alice.recall()] == ["alice private"]
    assert [m.body["text"] for m in await bob.recall()] == ["bob private"]

    # caching: the registry hands back the same object for a subject
    assert tenancy.brain_for("alice") is alice
    assert (await tenancy.resolve("tok-alice")) is alice

    # unauthenticated is refused
    refused = False
    try:
        await tenancy.resolve("tok-nobody")
    except Unauthenticated:
        refused = True
    assert refused, "an unknown token must be refused"

    # the heartbeat reaches every subject: age both out, one sweep forgets both
    for b in (alice, bob):
        rows = await b.recall(reinforce_on_recall=False)
        for m in rows:
            await at(store, m, NOW - 60 * DAY)            # ancient -> below the floor
    assert sorted(await tenancy.subjects()) == ["alice", "bob"]
    forgotten = await tenancy.decay_all(t=NOW)
    assert forgotten == 2, f"multi-subject sweep should forget both, got {forgotten}"
    assert await alice.recall(t=NOW) == [] and await bob.recall(t=NOW) == []

    print("MULTI-TENANT OK — one store serves N authenticated subjects, isolated; "
          "brains cached per subject; heartbeat sweeps every subject")


if __name__ == "__main__":
    asyncio.run(run())
