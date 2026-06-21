"""
focus.py — what the user wants the brain to pay attention to.

A "focus" is NOT a new feature, a new table, or a special engine. It is just a
memory of kind="focus" — "store anything" already covers it. The triage agent
recalls the user's foci and lets them steer filing: things under a focus are
remembered more readily and tagged with `dim:<focus>`; off-focus trivia is
treated as forgettable. Add a focus → similar things get archived under it later.

This keeps emotion / hobbies / habits out of the schema: they are simply focus
dimensions a user opts into, and the same generic triage handles any of them.
"""
from __future__ import annotations

from typing import Optional

# A suggested menu the user can opt into — NOT hardcoded behaviour, just defaults.
FOCUS_MENU = [
    "情绪",        # emotion / mood
    "兴趣爱好",     # hobbies / interests
    "生活习惯",     # habits / routines
    "目标进展",     # goals / progress
    "健康",        # health
    "人际关系",     # relationships
]


def set_focus(brain, bridge, dimension: str, note: str = "",
              clock: Optional[object] = None) -> dict:
    """Declare a focus dimension. Stored as a high-salience kind='focus' memory."""
    m = bridge.run(
        brain.remember(
            {"text": dimension, "note": note},
            kind="focus", salience=0.95, source="user",
            tags=["focus", f"dim:{dimension}"],
        )
    )
    if clock is not None:
        t = clock()
        m.happened_at = m.created_at = m.last_seen_at = t
        bridge.run(brain.store.update(m))
    return {"id": m.id, "dimension": dimension}


def active_foci(brain, bridge, clock: Optional[object] = None) -> list[str]:
    """The dimensions the user currently wants tracked (still alive)."""
    rows = bridge.run(
        brain.recall(kind="focus", limit=50, reinforce_on_recall=False,
                     t=clock() if clock is not None else None)
    )
    return [m.body.get("text") for m in rows if m.body.get("text")]
