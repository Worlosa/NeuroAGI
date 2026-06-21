"""
quickstart.py — the whole brain in one runnable file. No database needed.

    python examples/quickstart.py

Demonstrates every requirement:
  - store ANY information            -> remember()
  - forgetting                       -> decay + decay_sweep
  - todo + human-useful capability   -> capabilities.todo
  - register & schedule any agent    -> bus.register / bus.invoke
  - bidirectional / proactive        -> a local "notify" agent the brain calls on tick
"""
import asyncio
import time

from brain import Brain, InMemoryStore, effective_salience
from brain.capabilities import todo


async def main() -> None:
    brain = Brain(InMemoryStore(), subject="vincent")
    await todo.install(brain)

    # 1) store anything ------------------------------------------------------
    await brain.remember({"text": "loves spicy food"}, kind="fact", salience=0.9)
    await brain.remember({"text": "exceptional in music class, 40min focus"},
                         kind="observation", tags=["domain:music"], salience=0.8)
    m_trivial = await brain.remember({"text": "ate a sandwich"}, kind="observation",
                                     salience=0.2)

    hits = await brain.recall(query="music")
    print("recall 'music':", [m.body["text"] for m in hits])

    # 2) forgetting: age the trivial memory, sweep, confirm it's gone --------
    m_trivial.last_seen_at = time.time() - 60 * 86400        # 60 days untouched
    await brain.store.update(m_trivial)
    print("trivial effective salience now:", round(effective_salience(m_trivial), 4))
    forgotten = await brain.memories.decay_sweep("vincent")
    print("decay_sweep forgot:", forgotten, "memory(s)")
    assert (await brain.store.get(m_trivial.id)).forgotten_at is not None

    # 3) register an external-style agent (here a local 'notify' skill) ------
    inbox: list[str] = []

    async def notify_handler(action, args):
        inbox.append(args.get("text", ""))
        return {"ok": True}

    await brain.bus.register("notify", kind="local", handler=notify_handler,
                             manifest={"actions": {"send": {}}})
    print("capabilities:", [c["name"] for c in await brain.bus.capabilities()])

    # 4) brain -> agent : the brain calls a registered agent -----------------
    await brain.bus.invoke("notify", "send", {"text": "hello from the brain"})

    # 5) agent -> brain : an agent pushes a signal in ------------------------
    await brain.bus.ingest({"subject": "vincent", "kind": "observation",
                            "body": {"text": "skipped study session"},
                            "source": "fschoolai", "tags": ["domain:academic"]})

    # 6) proactive intervention: a due todo -> brain reaches out on tick -----
    await brain.bus.invoke("todo", "add",
                           {"title": "submit econ essay", "due": time.time() - 1})
    await brain.tick()                                       # heartbeat
    print("notify inbox after tick:", inbox)
    assert any("econ essay" in x for x in inbox), "brain should have intervened"

    print("\nOK — store / forget / todo / register / invoke / ingest / proactive all work.")


if __name__ == "__main__":
    asyncio.run(main())
