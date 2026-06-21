"""
brain_tools.py — adapter A: expose the brain's primitives as pyagent Tools.

This is what gives any pyagent agent a *decaying long-term memory* it otherwise
lacks (pyagent only has in-conversation `messages` + a global todo dict).

    tools = make_brain_tools(brain, bridge, subject="vincent", source="triage")
    for t in tools: registry.register(t)

Each tool is a normal pyagent `Tool` (name/description/parameters/execute).
`execute` is synchronous; it marshals the async brain call onto the brain loop
via the bridge. `remember`'s parameters are deliberately rich (kind / salience /
tags / audience) because *that schema IS how an NL message gets archived* — the
LLM choosing these values is the "how to file it" decision.
"""
from __future__ import annotations

import json
from typing import Optional

from pyagent.tool import Tool

from .bridge import AsyncBridge

# Lazy import to avoid a hard dependency cycle; Brain is only needed for typing.
try:  # pragma: no cover
    from brain import Brain
except Exception:  # pragma: no cover
    Brain = object  # type: ignore


def make_brain_tools(
    brain: "Brain",
    bridge: AsyncBridge,
    *,
    subject: Optional[str] = None,
    source: str = "agent",
    clock: Optional[object] = None,
) -> list[Tool]:
    """Build the 4 memory primitives as pyagent tools, bound to one scope.

    `clock`: an optional callable () -> epoch seconds. When given, new memories
    are stamped to simulated time (and recall is evaluated at that time). This is
    the same time-injection the core already supports via `t=` everywhere — it
    just lets a simulation (examples/sim_life.py) live in logical days. Omit it
    and everything uses the wall clock as before.
    """
    subj = subject or getattr(brain, "subject", "owner")

    def _stamp(m):
        if clock is not None:
            t = clock()
            m.happened_at = t
            m.created_at = t
            m.last_seen_at = t
            bridge.run(brain.store.update(m))
        return m

    # -- remember: store ANY info, with the filing decision exposed as params --
    def _remember(
        text: str,
        kind: str = "note",
        salience: float = 0.5,
        tags: Optional[list] = None,
        audience: Optional[list] = None,
    ) -> str:
        m = bridge.run(
            brain.remember(
                {"text": text},
                kind=kind,
                salience=float(salience),
                tags=tags or [],
                audience=audience or [],
                subject=subj,
                source=source,
            )
        )
        _stamp(m)
        return (
            f"[remembered] id={m.id} kind={m.kind} salience={m.salience} "
            f"tags={m.tags} audience={m.audience}"
        )

    remember_tool = Tool(
        name="remember",
        description=(
            "Persist a piece of information into long-term memory. Choose fields so "
            "the memory is filed well and forgets at the right rate:\n"
            "- kind: 'fact' (durable truths/preferences, salience 0.8-0.95), "
            "'observation' (events/behaviours, 0.4-0.7), 'todo' (actionable), "
            "'note' (misc, low). \n"
            "- salience 0..1 drives forgetting (half-life ~14 days); important -> higher.\n"
            "- tags: short labels like 'domain:academic', 'domain:health'.\n"
            "- audience: who ELSE may read it. [] = private; ['bob'] = also share with bob; "
            "['*'] = public. Only set when the user clearly wants to share."
        ),
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "The information to store."},
                "kind": {
                    "type": "string",
                    "description": "fact | observation | todo | note | intent",
                },
                "salience": {
                    "type": "number",
                    "description": "0..1 importance; higher survives longer.",
                },
                "tags": {"type": "array", "items": {"type": "string"}},
                "audience": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "extra readers; ['*'] = public.",
                },
            },
            "required": ["text"],
        },
        execute=lambda text, kind="note", salience=0.5, tags=None, audience=None: _remember(
            text, kind, salience, tags, audience
        ),
    )

    # -- recall: read back what's still alive (forgetting is automatic) --------
    def _recall(query: Optional[str] = None, kind: Optional[str] = None, limit: int = 10) -> str:
        rows = bridge.run(
            brain.recall(
                query=query, kind=kind, limit=int(limit),
                reinforce_on_recall=False,
                t=clock() if clock is not None else None,
            )
        )
        if not rows:
            return "[recall] (nothing alive matches)"
        items = [
            {
                "id": m.id,
                "kind": m.kind,
                "source": m.source,
                "text": m.body.get("text", m.body),
                "tags": m.tags,
            }
            for m in rows
        ]
        return "[recall]\n" + json.dumps(items, ensure_ascii=False, indent=2)

    recall_tool = Tool(
        name="recall",
        description=(
            "Read back relevant memories that are still 'alive' (decayed/forgotten "
            "ones are excluded automatically). Use this BEFORE remembering to avoid "
            "duplicates, and to gather context before giving advice."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "lexical filter (optional)."},
                "kind": {"type": "string", "description": "filter by kind (optional)."},
                "limit": {"type": "integer", "description": "max results (default 10)."},
            },
            "required": [],
        },
        execute=lambda query=None, kind=None, limit=10: _recall(query, kind, limit),
    )

    # -- reinforce / forget: keep-alive and deliberate forgetting --------------
    def _reinforce(id: int, amount: float = 0.2) -> str:
        m = bridge.run(brain.reinforce(int(id), float(amount)))
        return f"[reinforced] id={id} -> salience={m.salience}" if m else f"[reinforce] no such memory {id}"

    reinforce_tool = Tool(
        name="reinforce",
        description="Boost a memory's salience so it survives longer (use it or lose it).",
        parameters={
            "type": "object",
            "properties": {
                "id": {"type": "integer"},
                "amount": {"type": "number", "description": "default 0.2"},
            },
            "required": ["id"],
        },
        execute=lambda id, amount=0.2: _reinforce(id, amount),
    )

    def _forget(id: int) -> str:
        m = bridge.run(brain.forget(int(id)))
        return f"[forgotten] id={id}" if m else f"[forget] no such memory {id}"

    forget_tool = Tool(
        name="forget",
        description="Soft-forget a memory on purpose (kept for audit, excluded from recall).",
        parameters={
            "type": "object",
            "properties": {"id": {"type": "integer"}},
            "required": ["id"],
        },
        execute=lambda id: _forget(id),
    )

    return [remember_tool, recall_tool, reinforce_tool, forget_tool]
