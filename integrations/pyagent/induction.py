"""
induction.py — LLM need-mining at sleep time (the smart candidate source).

cortex/hypothesis.py grows need hypotheses deterministically (tag rules +
surface-similarity clustering). An LLM can mine DEEPER candidates — linking
"跳槽" to "换工作", reading intent behind complaints. This adapter runs that
induction as part of the nightly sleep, BEFORE consolidation compresses the
day's raws into a digest (repetition is the most valuable signal of the day;
induce first, then compress).

Wire it through register_sleep_capability's `induce` hook:

    engine = HypothesisEngine(brain, clock=clk)
    induce = make_sleep_induction(brain, bridge, llm, engine, subject=subject)
    register_sleep_capability(brain, bridge, llm, subject=subject, induce=induce)

Everything funnels through engine.propose(), so LLM-born candidates obey the
same evidence/confidence/promotion lifecycle as rule- and cluster-born ones.
"""
from __future__ import annotations

import json
from typing import Optional

from .bridge import AsyncBridge
from .consolidate import RAW_KINDS, _llm_text

_INDUCE_SYSTEM = (
    "You mine CANDIDATE USER NEEDS from one day of raw memories of a personal "
    "brain. You are given the day's raw notes, the user's focus dimensions, and "
    "the hypotheses already being tracked. Propose ONLY new needs that are "
    "hinted at REPEATEDLY or strongly today and are NOT already covered. "
    "Output STRICT JSON, nothing else: a list of "
    '{"text": "<一句话需求假设，用户的语言>", "dimension": "<可选的关注维度>"} '
    "— or [] if nothing qualifies. Be conservative: a need, not a fact."
)


def _parse_json_list(out: str) -> list[dict]:
    s = (out or "").strip()
    if s.startswith("```"):
        s = s.strip("`")
        s = s[s.find("["):] if "[" in s else s
    try:
        items = json.loads(s)
        return [i for i in items if isinstance(i, dict) and i.get("text")]
    except Exception:
        return []                                   # induction is best-effort


def make_sleep_induction(brain, bridge: AsyncBridge, llm, engine, *,
                         subject: str, foci: Optional[list] = None,
                         clock: Optional[object] = None):
    """Build the sync `induce(t, since) -> dict` hook for register_sleep_capability."""
    foci = foci or []

    def induce(t: float, since: float) -> dict:
        rows = bridge.run(brain.store.query(subject, include_forgotten=False, limit=2000))
        today = [m for m in rows
                 if m.kind in RAW_KINDS and since < m.happened_at <= t]
        if not today:
            return {"proposed": 0}
        open_hyps = [m for m in rows
                     if m.kind == "hypothesis" and m.body.get("status") == "candidate"]
        prompt = (
            f"用户关注的方面：{', '.join(foci) or '（未指定）'}\n\n"
            f"已在追踪的需求假设：\n"
            + ("\n".join(f"- {h.body.get('text')}" for h in open_hyps) or "（无）")
            + "\n\n今天的原始记录：\n"
            + "\n".join(f"- {m.body.get('text', m.body)}" for m in today)
        )
        items = _parse_json_list(_llm_text(llm, _INDUCE_SYSTEM, prompt))
        for item in items:
            bridge.run(engine.propose(item["text"],
                                      dimension=item.get("dimension"), t=t))
        return {"proposed": len(items)}

    return induce
