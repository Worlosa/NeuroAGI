"""
integrations/a2a — speak A2A (Agent2Agent) both ways, zero-dependency.

A2A (https://a2a-protocol.org) is a vendor-neutral protocol for *agent-to-agent*
collaboration across companies: each agent publishes an **Agent Card** (discovery)
and exposes a JSON-RPC endpoint; agents stay **opaque** (they expose skills, not
their internals). That opacity is exactly what you want when two independent
companies integrate — neither sees the other's internal schema.

This package is an *additive* layer (the brain core never changes):

    server.BrainA2AServer  — expose a Brain as an A2A agent (skills: recall / remember).
                             Lets any external company (e.g. FschoolAI) read context
                             and push learned signals over the wire.
    protocol               — the tiny shared shapes (Agent Card, Message, Task) so the
                             Python brain and a Node agent agree on the bytes.

The *client* side (brain -> external A2A agent) lives in the core bus as
`kind="a2a"` (see brain/bus.py `_invoke_a2a`) so registering an external agent is
just `bus.register(name, kind="a2a", endpoint=...)` — nothing here needed for that.

Design note: this is a faithful *subset* of A2A — synchronous `message/send`, a
single `DataPart` carrying `{skill, args}` in, a completed `Task` with one
`DataPart` artifact out. Enough to prove cross-company, cross-language calls;
streaming / long-running tasks / push-notifications are the documented next layer.
"""
from .oauth import OAuth2ClientCredentials
from .protocol import (
    PROTOCOL_VERSION,
    agent_card,
    completed_task,
    data_message,
    extract_data,
    new_id,
    skill,
)
from .registry import AgentRegistry
from .server import BrainA2AServer

__all__ = [
    "PROTOCOL_VERSION",
    "agent_card",
    "completed_task",
    "data_message",
    "extract_data",
    "new_id",
    "skill",
    "BrainA2AServer",
    "AgentRegistry",
    "OAuth2ClientCredentials",
]
