"""
protocol.py — the tiny shared shapes of A2A, so a Python brain and a Node agent
agree on the bytes. Zero-dependency (stdlib only).

We use a faithful subset of the Agent2Agent spec:

  Agent Card   GET {base}/.well-known/agent-card.json  -> describes the agent + skills
  Call         POST {card.url}  (JSON-RPC 2.0)  method "message/send"
                 params.message.parts = [{"kind":"data","data":{"skill","args"}}]
               -> result is a Task (state "completed") whose single artifact carries
                  one DataPart with the skill's return value.

The {skill, args} convention inside a DataPart is how we turn A2A's free-form
messages into a tool-like call without losing protocol compatibility (A2A allows
arbitrary DataParts). Both the brain's bus client (kind="a2a") and BrainA2AServer
speak exactly this, and so does the FschoolAI Node agent.
"""
from __future__ import annotations

import uuid
from typing import Any

PROTOCOL_VERSION = "0.2.5"


def new_id() -> str:
    return uuid.uuid4().hex


# OpenAPI-style bearer security (A2A advertises auth in the card; calls carry it).
BEARER_SCHEME = {"bearer": {"type": "http", "scheme": "bearer",
                            "description": "Per-partner bearer token on message/send."}}
BEARER_SECURITY = [{"bearer": []}]


def agent_card(
    *, name: str, url: str, skills: list[dict], description: str = "",
    version: str = "1.0.0", security_schemes: dict | None = None,
    security: list | None = None,
) -> dict:
    """Build an A2A Agent Card (the public, opaque description of an agent).

    When `security_schemes`/`security` are given they're advertised so a client
    knows it must authenticate (the card stays public; calls carry the token).
    """
    card = {
        "protocolVersion": PROTOCOL_VERSION,
        "name": name,
        "description": description,
        "url": url,                                   # the JSON-RPC endpoint
        "version": version,
        "capabilities": {"streaming": False, "pushNotifications": False},
        "defaultInputModes": ["application/json"],
        "defaultOutputModes": ["application/json"],
        "skills": skills,                             # [{id,name,description,tags}]
    }
    if security_schemes:
        card["securitySchemes"] = security_schemes
    if security:
        card["security"] = security
    return card


def skill(id: str, name: str, description: str, tags: list[str] | None = None) -> dict:
    return {"id": id, "name": name, "description": description, "tags": tags or []}


def data_message(skill_id: str, args: dict, *, role: str = "user") -> dict:
    """An A2A Message carrying a single DataPart of {skill, args}."""
    return {
        "role": role,
        "messageId": new_id(),
        "kind": "message",
        "parts": [{"kind": "data", "data": {"skill": skill_id, "args": args}}],
    }


def completed_task(data: Any, *, context_id: str | None = None) -> dict:
    """A finished A2A Task whose one artifact returns `data` as a DataPart."""
    return {
        "id": new_id(),
        "contextId": context_id or new_id(),
        "status": {"state": "completed"},
        "artifacts": [{
            "artifactId": new_id(),
            "parts": [{"kind": "data", "data": data}],
        }],
        "kind": "task",
    }


def extract_data(result: dict) -> Any:
    """Pull the DataPart payload out of a Task or Message result."""
    if not isinstance(result, dict):
        return result
    kind = result.get("kind")
    if kind == "task":
        arts = result.get("artifacts") or []
        if arts and arts[0].get("parts"):
            return arts[0]["parts"][0].get("data")
        # some agents put the answer in status.message instead
        msg = (result.get("status") or {}).get("message")
        if msg:
            return extract_data(msg)
        return None
    if kind == "message":
        parts = result.get("parts") or []
        if parts:
            return parts[0].get("data")
        return None
    # already unwrapped
    return result


# -- JSON-RPC 2.0 envelopes -------------------------------------------------- #
def rpc_request(method: str, params: dict, *, id: str | None = None) -> dict:
    return {"jsonrpc": "2.0", "id": id or new_id(), "method": method, "params": params}


def rpc_ok(id: Any, result: Any) -> dict:
    return {"jsonrpc": "2.0", "id": id, "result": result}


def rpc_err(id: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": id, "error": {"code": code, "message": message}}
