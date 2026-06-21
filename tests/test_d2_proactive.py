"""
D2 — PROACTIVE intervention: a due todo makes the brain reach OUT on the heartbeat.

User story: Vincent adds a todo with a deadline and wires a notifier. When the
deadline passes he doesn't have to ask — on the next heartbeat (tick) the brain
notices the overdue todo and pings the notifier. If no notifier exists it records
an intervention intent. And it must not nag: a second heartbeat doesn't re-fire.

Proves: bidirectional + PROACTIVE — the brain acts without a prompt, has a
fallback, doesn't repeat, and respects completion.

NOTE: the todo_due watcher compares against real wall-clock time.time(), so the
overdue/not-due deadlines here are set relative to real now, not injected time.
"""
import asyncio
import time

from brain import Brain, InMemoryStore
from brain.capabilities import todo
from _util import texts


async def run() -> None:
    store = InMemoryStore()
    brain = Brain(store, subject="vincent")
    await todo.install(brain)                     # registers 'todo' skill + due-watcher

    inbox = []
    async def notify_handler(action, args):
        inbox.append(args.get("text", ""))
        return {"ok": True}
    await brain.bus.register("notify", kind="local", handler=notify_handler,
                             manifest={"actions": {"send": {}}})

    add = await brain.bus.invoke("todo", "add",
                                 {"title": "submit econ essay", "due": time.time() - 1})
    await brain.bus.invoke("todo", "add",
                           {"title": "future task", "due": time.time() + 3600})

    # first heartbeat: brain proactively notifies for the overdue todo only
    res1 = await brain.tick()
    assert res1["watchers"] == 1 and "forgotten" in res1
    assert sum("econ essay" in m for m in inbox) == 1
    assert not any("future task" in m for m in inbox)

    # no-nag guard: a second heartbeat does not re-fire
    await brain.tick()
    assert len(inbox) == 1
    assert (await store.get(add["id"])).body.get("_nudged") is True

    # completion stops future intervention
    await brain.bus.invoke("todo", "complete", {"id": add["id"]})
    await brain.tick()
    assert len(inbox) == 1

    # variant B: no notifier registered -> the brain records an intervention intent
    store2 = InMemoryStore()
    erin = Brain(store2, subject="erin")
    await todo.install(erin)
    await erin.bus.invoke("todo", "add", {"title": "renew passport", "due": time.time() - 1})
    await erin.tick()
    intents = await erin.recall(kind="intervention", reinforce_on_recall=False)
    assert intents and intents[0].source == "brain"
    assert intents[0].body.get("title") == "renew passport"
    assert "intervention" in intents[0].tags

    print("D2 OK — proactive: brain notifies overdue todo, falls back to intent, no nag")


if __name__ == "__main__":
    asyncio.run(run())
