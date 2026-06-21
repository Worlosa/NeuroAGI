"""
consolidate.py — "sleep": nightly memory consolidation + proactive reflection.

Two operations, both built from existing primitives — NO new core mechanism:

  sleep_consolidate(...)   compress the day's raw notes into ONE digest memory
                           (LLM writes the prose; tags/score computed in code),
                           forget the absorbed raws, then run the mechanical
                           decay sweep. = compress + merge + forget + rescore.

  install_reflection(...)  register a `support` agent on the bus + a heartbeat
                           watcher whose TRIGGER is deterministic (an emotional
                           streak the user asked to track) and whose RESPONSE is
                           a real LLM agent that composes & saves an intervention.
                           = the brain reaching out on its own, from accumulated
                             memory, with nobody asking.

Both reuse remember / recall / forget / decay_sweep / bus + a watcher. The split
is the project's ethos: the kernel does mechanical forgetting; the "thick"
intelligence (summarising, comforting) lives here as agents.
"""
from __future__ import annotations

from typing import Optional

from pyagent.agent import Agent
from pyagent.tool import ToolRegistry

from .agent_capability import register_agent_capability
from .brain_tools import make_brain_tools
from .bridge import AsyncBridge

RAW_KINDS = {"observation", "note"}

_DIGEST_SYSTEM = (
    "You consolidate a day's raw notes into ONE short digest (2-4 sentences, the "
    "user's language). Keep what matters for the long run — especially anything "
    "under the user's focus areas — and drop trivia. Output ONLY the digest text."
)

_SUPPORT_SYSTEM = (
    "You are a caring companion inside a personal brain. You are handed the user's "
    "recent low-moments. Write ONE warm, specific, non-preachy message (the user's "
    "language), then save it with remember(kind='intervention', salience=0.6, "
    "tags=['intervention','emotion:support']). Then reply with that message."
)


def _llm_text(llm, system: str, user: str) -> str:
    out = llm.stream_chat(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        tools=None,
    )
    return (out.get("content") or "").strip()


def sleep_consolidate(
    brain, bridge: AsyncBridge, llm, *, subject: str,
    t: float, since: float, foci: Optional[list] = None,
) -> dict:
    """Fold raw memories in (since, t] into one digest; forget them; decay-sweep."""
    foci = foci or []
    rows = bridge.run(brain.store.query(subject, include_forgotten=False, limit=2000))
    today = [
        m for m in rows
        if m.kind in RAW_KINDS and since < m.happened_at <= t and m.forgotten_at is None
    ]
    report = {"absorbed": 0, "digest_id": None, "forgotten": 0}

    if today:
        listing = "\n".join(f"- {m.body.get('text', m.body)}" for m in today)
        prompt = (f"用户关注的方面：{', '.join(foci) or '（未指定）'}\n\n今天的原始记录：\n{listing}")
        digest_text = _llm_text(llm, _DIGEST_SYSTEM, prompt) or f"本日要点：{listing}"

        # tags/score computed in code (deterministic), not by the LLM:
        tag_union = sorted({tg for m in today for tg in m.tags})
        focus_hits = sum(1 for tg in tag_union if tg.startswith("dim:")
                         and tg[4:] in foci)
        salience = min(0.9, 0.5 + 0.1 * focus_hits)
        dm = bridge.run(brain.remember(
            {"text": digest_text, "absorbed": len(today)},
            kind="digest", salience=salience, subject=subject, source="sleep",
            tags=sorted(set(tag_union) | {"digest"}),
        ))
        dm.happened_at = dm.created_at = dm.last_seen_at = t
        bridge.run(brain.store.update(dm))
        report["digest_id"] = dm.id
        report["absorbed"] = len(today)
        for m in today:                      # merge = forget the absorbed raws
            bridge.run(brain.forget(m.id))

    report["forgotten"] = bridge.run(brain.memories.decay_sweep(subject, t=t))
    return report


def install_reflection(
    brain, bridge: AsyncBridge, llm, *, subject: str,
    foci: Optional[list] = None, streak: int = 3, clock: Optional[object] = None,
    gate=None,
) -> None:
    """Register a `support` agent + a heartbeat watcher that fires on a low-mood streak.

    The TRIGGER is deterministic and self-contained: count emotion:negative
    memories NEWER than the last intervention; if >= `streak`, the brain reaches
    out. Using the last-intervention watermark means it won't nag once it has
    addressed a low patch — only a fresh streak fires it again. The RESPONSE is
    a real LLM `support` agent that composes & saves the message.

    Only active if the user actually opted to track emotion.

    `gate` (optional): a cortex.PolicyGate. When given, the outreach goes
    through the intervention policy (quiet hours / budget / cooldown) instead
    of invoking the support agent directly. (This watcher is the hard-coded
    special case of cortex/hypothesis.py's rule streaks — kept for the
    emotion focus; new dimensions should prefer engine.rule(...).)
    """
    foci = foci or []

    def support_factory() -> Agent:
        reg = ToolRegistry()
        for tl in make_brain_tools(brain, bridge, subject=subject,
                                   source="support", clock=clock):
            reg.register(tl)
        return Agent(llm=llm, tool_registry=reg, system_prompt=_SUPPORT_SYSTEM,
                     max_rounds=4, enable_logging=False)

    register_agent_capability(
        brain, bridge, "support", support_factory,
        {"description": "compose & save a caring message", "internal": True,
         "actions": {"comfort": {}}},
        prompt_builder=lambda a, args: (
            "用户最近的低落片段：\n" + "\n".join(f"- {x}" for x in args.get("recent", []))
            + "\n请写一句温暖具体的话并保存。"),
    )

    watch_emotion = any("情绪" in f or "emotion" in f.lower() for f in foci)

    @brain.watch
    async def reflect(b) -> None:
        if not watch_emotion:
            return
        t = clock() if clock is not None else None
        rows = await b.recall(limit=300, reinforce_on_recall=False, t=t)
        last_iv = max([m.happened_at for m in rows
                       if m.kind == "intervention" and m.source == "support"], default=0.0)
        negs = sorted([m for m in rows if "emotion:negative" in m.tags
                       and m.happened_at > last_iv], key=lambda m: m.happened_at)
        if len(negs) >= streak:
            args = {"recent": [m.body.get("text") for m in negs[-streak:]]}
            if gate is not None:
                await gate.invoke("support", "comfort", args,
                                  importance=0.85, dedup_key="support.comfort")
            else:
                await b.bus.invoke("support", "comfort", args)
