"""
agent_capability.py — adapter B: register a pyagent Agent as a brain capability.

This is the inverse of brain_tools. brain_tools let an agent USE the brain;
this lets the BRAIN drive a real LLM agent. After registration:

    brain.bus.invoke("coach", "advise", {...})   # -> runs a real pyagent Agent
    # and the same agent is reachable from the heartbeat (tick/watch) for
    # proactive intervention.

Concurrency note (important): the bus handler is a coroutine running on the
brain loop, but `Agent.run` is a *blocking* sync call that itself re-enters the
brain loop (its recall/remember tools go through the bridge). Running it inline
would deadlock the loop. So we offload `Agent.run` to a worker thread via
`run_in_executor`; the loop stays free to service the agent's own brain calls.
"""
from __future__ import annotations

import asyncio
from typing import Callable, Optional

from .bridge import AsyncBridge

try:  # pragma: no cover
    from brain import Brain
except Exception:  # pragma: no cover
    Brain = object  # type: ignore

# agent_factory() -> a fresh pyagent Agent (fresh = isolated context per call)
AgentFactory = Callable[[], object]
# prompt_builder(action, args) -> the user prompt string handed to the agent
PromptBuilder = Callable[[str, dict], str]


def _default_prompt(action: str, args: dict) -> str:
    import json

    return f"Action requested: {action}\nInput:\n{json.dumps(args, ensure_ascii=False, indent=2)}"


def register_agent_capability(
    brain: "Brain",
    bridge: AsyncBridge,
    name: str,
    agent_factory: AgentFactory,
    manifest: dict,
    *,
    prompt_builder: Optional[PromptBuilder] = None,
    mint_key: bool = False,
) -> dict:
    """Wire a pyagent Agent onto the bus as a `local` capability."""
    build_prompt = prompt_builder or _default_prompt

    async def handler(action: str, args: dict) -> dict:
        prompt = build_prompt(action, args or {})
        agent = agent_factory()  # fresh, isolated conversation per invocation
        loop = asyncio.get_running_loop()
        # run the blocking agent off the loop so its brain tools don't deadlock
        result = await loop.run_in_executor(None, agent.run, prompt)
        content = getattr(result, "content", str(result))
        return {"ok": True, "agent": name, "action": action, "content": content}

    return bridge.run(
        brain.bus.register(
            name, kind="local", handler=handler, manifest=manifest, mint_key=mint_key
        )
    )
