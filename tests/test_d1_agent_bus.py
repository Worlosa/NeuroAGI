"""
D1 — Agent on the bus: register, brain->agent invoke, agent->brain ingest.

User story: Vincent connects an external study-coach agent ('coach'). The brain
can call out to the coach (invoke), and the coach can push observations back in
(ingest) which then surface in normal recall.

Proves: the bus is bidirectional, ingested signals become first-class decayable
memories, idempotent re-ingest is safe, and unknown agents are rejected.
"""
import asyncio

from brain import Brain, InMemoryStore
from _util import NOW, texts


async def run() -> None:
    store = InMemoryStore()
    brain = Brain(store, subject="vincent")

    calls = []
    async def coach_handler(action, args):
        calls.append((action, args))
        return {"ok": True, "echo": args}

    reg = await brain.bus.register("coach", kind="local", handler=coach_handler,
                                   manifest={"actions": {"nudge": {}}}, mint_key=True)
    assert "key" in reg                                   # scoped key shown once
    caps = {c["name"]: c for c in await brain.bus.capabilities()}
    assert "coach" in caps and caps["coach"]["status"] == "active"

    # brain -> agent
    result = await brain.bus.invoke("coach", "nudge", {"text": "review chapter 4"})
    assert result == {"ok": True, "echo": {"text": "review chapter 4"}}
    assert calls == [("nudge", {"text": "review chapter 4"})]

    # agent -> brain (coach minted a key, so its ingest must present it)
    sig = {"subject": "vincent", "kind": "observation",
           "body": {"text": "skipped study session"}, "source": "coach",
           "tags": ["domain:academic"], "salience": 0.6, "idem": "coach-evt-1",
           "key": reg["key"]}
    out1 = await brain.bus.ingest(sig)
    assert out1["ok"] and isinstance(out1["memory_id"], int)

    got = await brain.recall(query="study", t=NOW)
    assert texts(got) == ["skipped study session"]
    assert got[0].source == "coach" and "domain:academic" in got[0].tags

    # idempotent re-ingest (same idem) -> same row, no duplicate
    out2 = await brain.bus.ingest(sig)
    assert out2["memory_id"] == out1["memory_id"]
    obs = await brain.recall(kind="observation", t=NOW, reinforce_on_recall=False)
    assert len(obs) == 1, "re-ingest must not create a duplicate"

    # unknown / unregistered agent is rejected
    try:
        await brain.bus.invoke("ghost", "x")
        assert False, "invoking an unknown capability must raise"
    except KeyError:
        pass

    print("D1 OK — bus is bidirectional (invoke out / ingest in), idempotent, gated")


if __name__ == "__main__":
    asyncio.run(run())
