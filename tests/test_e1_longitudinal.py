"""
E1 — End-to-end longitudinal story: accumulate, share, decay, proactively nudge.

A capstone that strings the requirements into one realistic narrative. Over a
month Alice (reads the 'team' space) collaborates in that space, shares one item
privately with Bob, posts one public notice, accumulates personal notes that
decay, and gets a proactive deadline nudge — all on injected time except the
todo deadline (the watcher uses wall-clock).
"""
import asyncio
import time

from brain import Brain, InMemoryStore
from brain.capabilities import todo
from _util import NOW, DAY, at, texts


async def run() -> None:
    store = InMemoryStore()
    alice = Brain(store, subject="alice", reads=["team"])
    bob = Brain(store, subject="bob", reads=["team"])
    await todo.install(alice)
    inbox = []
    async def notify_handler(action, args):
        inbox.append(args.get("text", ""))
        return {"ok": True}
    await alice.bus.register("notify", kind="local", handler=notify_handler,
                             manifest={"actions": {"send": {}}})
    await alice.create_space("team")          # alice may write the shared 'team' scope

    # day 0: accumulate a realistic mix --------------------------------------
    low = []
    for i in range(3):
        m = await alice.remember({"text": f"random thought {i}"}, salience=0.2, happened_at=NOW)
        await at(store, m, NOW); low.append(m)
    fact = await alice.remember({"text": "allergic to penicillin"}, kind="fact",
                                salience=0.9, happened_at=NOW); await at(store, fact, NOW)
    teamnote = await alice.remember({"text": "ship v2 friday"}, subject="team",
                                    salience=0.8, happened_at=NOW); await at(store, teamnote, NOW)
    targeted = await alice.remember({"text": "for bob: review my PR"}, audience=["bob"],
                                    salience=0.9, happened_at=NOW); await at(store, targeted, NOW)
    public = await alice.remember({"text": "office closed monday"}, audience=["*"],
                                  salience=0.9, happened_at=NOW); await at(store, public, NOW)

    # day-0 isolation + sharing ----------------------------------------------
    bob0 = texts(await bob.recall(t=NOW))
    assert "ship v2 friday" in bob0 and "for bob: review my PR" in bob0 and "office closed monday" in bob0
    assert not any("random thought" in (x or "") for x in bob0)
    assert "allergic to penicillin" not in bob0
    alice0 = texts(await alice.recall(t=NOW))
    assert "allergic to penicillin" in alice0 and "ship v2 friday" in alice0

    # advance 30 days: reinforce the fact, then forget the stale --------------
    t30 = NOW + 30 * DAY
    await alice.recall(query="penicillin", t=t30)                 # use-it-or-lose-it
    forgotten_alice = await alice.memories.decay_sweep("alice", t=t30)
    await alice.memories.decay_sweep("team", t=t30)

    assert forgotten_alice >= 3, "the 3 low personal notes should have faded"
    for m in low:
        assert (await store.get(m.id)).forgotten_at is not None
    assert (await store.get(fact.id)).last_seen_at == t30         # reinforced, survives

    alice30 = texts(await alice.recall(t=t30, reinforce_on_recall=False))
    assert "allergic to penicillin" in alice30
    assert not any("random thought" in (x or "") for x in alice30)

    # sharing still holds a month later --------------------------------------
    bob30 = texts(await bob.recall(t=t30, reinforce_on_recall=False))
    assert "office closed monday" in bob30 and "for bob: review my PR" in bob30
    assert texts(await store.visible(["carol"])) == ["office closed monday"]  # outsider: public only

    # proactive nudge fired exactly once -------------------------------------
    # (the due-watcher uses wall-clock, so add the deadline todo on real time,
    #  exactly as the live heartbeat would see it)
    await alice.bus.invoke("todo", "add", {"title": "send team report", "due": time.time() - 1})
    res = await alice.tick()
    assert res["watchers"] == 1
    assert sum("send team report" in m for m in inbox) == 1
    await alice.tick()
    assert sum("send team report" in m for m in inbox) == 1       # no nag

    print("E1 OK — longitudinal: accumulate + share + decay + proactive nudge, all consistent")


if __name__ == "__main__":
    asyncio.run(run())
