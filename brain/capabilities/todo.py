"""
todo.py — the first capability, and the template for every human-useful skill.

It shows the whole pattern in one file:

  1. a LOCAL skill (add / list / complete) registered on the bus, and
  2. a WATCHER that lets the brain proactively surface due todos —
     i.e. the brain reaching OUT, not just answering.

A todo is just a memory of kind="todo" with body {title, due, done}. No new
table, no schema change: "store anything" already covers it.
"""
from __future__ import annotations

import time

from ..core import Brain

MANIFEST = {
    "description": "Track and complete todos for the owner.",
    "actions": {
        "add":      {"args": {"title": "str", "due": "epoch seconds (optional)"}},
        "list":     {"args": {"only_open": "bool (optional)"}},
        "complete": {"args": {"id": "memory id"}},
    },
    "triggers": ["todo.due"],
}


async def install(brain: Brain) -> None:
    """Wire the todo skill + its proactive watcher into a brain."""

    async def handler(action: str, args: dict) -> dict:
        if action == "add":
            m = await brain.remember(
                {"title": args["title"], "due": args.get("due"), "done": False},
                kind="todo", source="todo", salience=0.7,
                tags=["todo"] + (["due"] if args.get("due") else []),
            )
            return {"ok": True, "id": m.id}

        if action == "list":
            rows = await brain.recall(kind="todo", limit=100, reinforce_on_recall=False)
            items = [
                {"id": m.id, **m.body}
                for m in rows
                if not (args.get("only_open") and m.body.get("done"))
            ]
            return {"ok": True, "todos": items}

        if action == "complete":
            m = await brain.store.get(int(args["id"]))
            if not m or m.kind != "todo":
                return {"ok": False, "error": "not a todo"}
            m.body["done"] = True
            m.salience = 0.3                          # done todos fade faster
            await brain.store.update(m)
            return {"ok": True, "id": m.id}

        return {"ok": False, "error": f"unknown action: {action}"}

    # register as a local (in-process) capability — persists + wires handler
    await brain.bus.register("todo", kind="local", handler=handler, manifest=MANIFEST)

    # proactive watcher: surface todos whose due time has passed -------------
    @brain.watch
    async def todo_due(b: Brain) -> None:
        now = time.time()
        rows = await b.recall(kind="todo", limit=200, reinforce_on_recall=False)
        for m in rows:
            due = m.body.get("due")
            if m.body.get("done") or not due or due > now:
                continue
            if m.body.get("_nudged"):                 # don't nag every tick
                continue
            m.body["_nudged"] = True
            await b.store.update(m)
            # the brain reaches OUT: notify if a notifier is registered,
            # otherwise record an intent so any agent can pick it up.
            payload = {"todo_id": m.id, "title": m.body.get("title"), "due": due}
            notifier = await b.store.get_capability("notify")
            if notifier:
                await b.bus.invoke("notify", "send",
                                   {"text": f"due: {m.body.get('title')}", **payload})
            else:
                await b.remember(payload, kind="intervention", source="brain",
                                 salience=0.8, tags=["intervention", "todo"])
