"""
bus_tools.py — expose the brain's capability bus to a pyagent agent.

Two tools that turn an LLM agent into a *router*:

    list_capabilities  — see which downstream agents are registered (who can I hand off to?)
    dispatch           — brain.bus.invoke(name, action, args): hand this off to one of them

This is the "要不要调度到注册进来的 agent" decision made concrete: the triage
agent calls `dispatch` when an incoming message is better handled by a
specialised agent (e.g. a study coach) than by just filing a memory.
"""
from __future__ import annotations

import json
from typing import Optional

from pyagent.tool import Tool

from cortex.policy import confirm_pending, file_pending_action

from .bridge import AsyncBridge

try:  # pragma: no cover
    from brain import Brain
except Exception:  # pragma: no cover
    Brain = object  # type: ignore


def make_bus_tools(brain: "Brain", bridge: AsyncBridge) -> list[Tool]:
    def _list() -> str:
        caps = bridge.run(brain.bus.capabilities())
        # hide INTERNAL capabilities (e.g. proactive notifiers driven by the
        # heartbeat) — those are not for routing user messages to.
        view = [
            {"name": c["name"], "manifest": c.get("manifest", {})}
            for c in caps
            if c.get("status") == "active" and not c.get("manifest", {}).get("internal")
        ]
        if not view:
            return "[capabilities] (none registered)"
        return "[capabilities]\n" + json.dumps(view, ensure_ascii=False, indent=2)

    list_tool = Tool(
        name="list_capabilities",
        description=(
            "List the downstream agents/skills registered on the bus, with the "
            "actions each one accepts. Call this to decide whom to hand a task to."
        ),
        parameters={"type": "object", "properties": {}, "required": []},
        execute=lambda: _list(),
    )

    def _dispatch(capability: str, action: str, args: Optional[dict] = None) -> str:
        cap = bridge.run(brain.store.get_capability(capability))
        if cap and cap.get("manifest", {}).get("internal"):
            return (f"[Error] '{capability}' is an internal/proactive capability and is "
                    "not routable from triage; it is driven by the heartbeat.")
        # high-side-effect actions (manifest {"confirm": true}) are NOT executed
        # on the spot: file a pending_action and wait for explicit user consent.
        spec = (cap or {}).get("manifest", {}).get("actions", {}).get(action, {})
        if isinstance(spec, dict) and spec.get("confirm"):
            pm = bridge.run(file_pending_action(
                brain, capability, action, args or {}, source="triage"))
            return (f"[pending confirmation] '{capability}.{action}' has real-world "
                    f"side effects and was NOT executed. Filed as pending_action "
                    f"id={pm.id}; tell the user and wait for their explicit approval "
                    f"(then use confirm_action).")
        try:
            result = bridge.run(brain.bus.invoke(capability, action, args or {}))
            return f"[dispatched -> {capability}.{action}]\n" + json.dumps(
                result, ensure_ascii=False, indent=2
            )
        except KeyError as e:
            return f"[Error] unknown/inactive capability: {e}"
        except Exception as e:
            return f"[Error] dispatch to {capability}.{action} failed: {e}"

    dispatch_tool = Tool(
        name="dispatch",
        description=(
            "Hand this matter off to a registered downstream agent and return its "
            "result. Use it when the message needs ACTION or expertise a specialised "
            "agent provides (not just filing a memory). Check list_capabilities first."
        ),
        parameters={
            "type": "object",
            "properties": {
                "capability": {"type": "string", "description": "registered agent name."},
                "action": {"type": "string", "description": "action from its manifest."},
                "args": {"type": "object", "description": "action arguments."},
            },
            "required": ["capability", "action"],
        },
        execute=lambda capability, action, args=None: _dispatch(capability, action, args),
    )

    def _confirm(pending_id: int, approve: bool = True) -> str:
        result = bridge.run(confirm_pending(brain, int(pending_id), approve=approve))
        return "[confirm_action]\n" + json.dumps(result, ensure_ascii=False, indent=2)

    confirm_tool = Tool(
        name="confirm_action",
        description=(
            "Execute (approve=true) or cancel (approve=false) a previously pending "
            "high-side-effect action — ONLY after the user has explicitly decided. "
            "Find pending ones via recall(kind='pending_action')."
        ),
        parameters={
            "type": "object",
            "properties": {
                "pending_id": {"type": "integer", "description": "the pending_action memory id."},
                "approve": {"type": "boolean", "description": "true = execute, false = cancel."},
            },
            "required": ["pending_id"],
        },
        execute=lambda pending_id, approve=True: _confirm(pending_id, approve),
    )

    return [list_tool, dispatch_tool, confirm_tool]
