"""
_agentbrain.py — shared scaffold for the USER-STORY examples (not a test).

examples/ tells user STORIES: runnable, narrated scenarios of the brain + real
LLM agents in use. tests/ asserts narrow invariants. This file is the common
wiring so each story_*.py stays short and reads like a story.

A `Scenario` owns one shared store + one async bridge + one LLM, and hands you
per-user brains, each with its own triage (perception) agent. You then just
`tell(user, "natural language ...")` and `show_memory(user)`.

All examples need the pyagent repo importable and (for the real LLM) network to
the endpoint in pyagent's config.yaml.
"""
from __future__ import annotations

import os
import sys
import time

# make `brain` and `integrations` importable when run as `python examples/story_*.py`
HERE = os.path.dirname(os.path.abspath(__file__))
NEURO_ROOT = os.path.dirname(HERE)
PYAGENT_ROOT = os.environ.get("PYAGENT_ROOT", "/Users/bytedance/workspace/pyagent")
for _p in (NEURO_ROOT, PYAGENT_ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from brain import Brain, InMemoryStore  # noqa: E402

from integrations.pyagent import (  # noqa: E402
    AsyncBridge,
    build_triage_agent,
    load_llm,
    register_coach,
)

DAY = 86400.0
NOW = time.time()


def hr(ch: str = "=") -> None:
    print(ch * 72)


def banner(title: str) -> None:
    print()
    hr()
    print(f"  {title}")
    hr()


def says(name: str, msg: str) -> None:
    print(f"\n🧑 {name}：{msg}")


class Scenario:
    """One shared world: a store + bridge + LLM, with per-user brains & triage."""

    def __init__(self, *, llm=None) -> None:
        self.store = InMemoryStore()
        self.bridge = AsyncBridge()
        self.llm = llm or load_llm()
        self.brains: dict[str, Brain] = {}
        self._triages: dict[str, object] = {}

    # -- setup ------------------------------------------------------------- #
    def add_user(self, subject: str, reads: list | None = None) -> Brain:
        b = Brain(self.store, subject=subject, reads=reads or [])
        self.brains[subject] = b
        return b

    def triage(self, subject: str):
        if subject not in self._triages:
            self._triages[subject] = build_triage_agent(
                self.brains[subject], self.bridge, self.llm, subject=subject
            )
        return self._triages[subject]

    def add_coach(self, subject: str) -> dict:
        return register_coach(self.brains[subject], self.bridge, self.llm, subject=subject)

    # -- interaction ------------------------------------------------------- #
    def tell(self, subject: str, msg: str) -> str:
        """A user speaks natural language; their triage agent perceives & files it."""
        says(subject, msg)
        out = self.triage(subject).run(msg)
        print(f"\n>>> [{subject} 的分诊小结] {out.content}")
        return out.content

    def run(self, coro):
        return self.bridge.run(coro)

    def recall(self, subject: str, **kw):
        kw.setdefault("reinforce_on_recall", False)
        return self.bridge.run(self.brains[subject].recall(**kw))

    def show_memory(self, subject: str, *, t=None, title: str | None = None):
        rows = self.recall(subject, limit=50, t=t)
        print(f"\n📓 {title or subject + ' 还活着的记忆'}：")
        if not rows:
            print("   (空)")
        for m in rows:
            aud = f" aud={m.audience}" if m.audience else ""
            text = m.body.get("text") or m.body.get("title") or m.body
            print(f"   [{m.kind:11}] src={m.source:7} sal={m.salience:.2f}{aud} "
                  f":: {text}")
        return rows

    def close(self) -> None:
        self.bridge.close()
