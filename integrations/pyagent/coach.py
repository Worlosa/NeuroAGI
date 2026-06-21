"""
coach.py — the study-coach as a REAL LLM subagent registered on the bus.

This replaces the echo-stub `coach_handler` of test_d1 with a genuine pyagent
Agent that:
  1. uses `recall` to read the student's history (decaying long-term memory),
  2. reasons and produces concrete advice,
  3. writes its advice back into the brain with `remember` (kind='intent',
     source='coach') — i.e. it INGESTS a signal the way an external agent would.

It is given ONLY the brain memory tools (a limited tool set, exactly like a
pyagent subagent), bound to the student's subject scope.
"""
from __future__ import annotations

from pyagent.agent import Agent
from pyagent.tool import ToolRegistry

from .agent_capability import register_agent_capability
from .brain_tools import make_brain_tools
from .bridge import AsyncBridge

COACH_SYSTEM_PROMPT = (
    "You are a study coach embedded in a student's personal 'brain'.\n"
    "You are invoked when the student reports a study situation that needs help.\n"
    "## What to do (use tools, don't just talk):\n"
    "1. Call `recall` first to read the student's recent history and any prior advice.\n"
    "2. Form ONE concrete, encouraging, actionable suggestion tailored to what you saw.\n"
    "3. Persist it with `remember(kind='intent', salience=0.7, tags=['domain:academic','coach'])` "
    "so the plan survives and the student (and other agents) can see it later.\n"
    "4. Then reply with a short final message stating the advice. Keep it concise.\n"
    "Do not invent facts about the student beyond what recall returns and the input."
)

COACH_MANIFEST = {
    "description": "A study coach that reads history and gives/records actionable advice.",
    "actions": {
        "advise": {"args": {"situation": "str — the student's reported situation"}}
    },
}


def _coach_prompt(action: str, args: dict) -> str:
    situation = args.get("situation") or args.get("text") or str(args)
    return (
        f"The student reported the following situation:\n\n{situation}\n\n"
        "Recall their history, then give and record one concrete piece of advice."
    )


def register_coach(
    brain,
    bridge: AsyncBridge,
    llm,
    *,
    subject: str,
    max_rounds: int = 6,
) -> dict:
    """Register the coach capability backed by a fresh Agent per invocation."""

    def agent_factory() -> Agent:
        registry = ToolRegistry()
        for t in make_brain_tools(brain, bridge, subject=subject, source="coach"):
            registry.register(t)
        return Agent(
            llm=llm,
            tool_registry=registry,
            system_prompt=COACH_SYSTEM_PROMPT,
            max_rounds=max_rounds,
            enable_logging=False,
        )

    return register_agent_capability(
        brain,
        bridge,
        "coach",
        agent_factory,
        COACH_MANIFEST,
        prompt_builder=_coach_prompt,
        mint_key=True,
    )
