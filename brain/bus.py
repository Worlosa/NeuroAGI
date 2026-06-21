"""
bus.py — the bidirectional capability bus.

A "capability" is anything the brain can DO or anything that can feed it: a todo
manager, a notifier, an external agent. It is described by a tiny manifest and
reached through one of three lightweight transports — exactly the skill/MCP idea:

    kind = "local"  -> a Python callable registered in-process (a built-in skill)
    kind = "http"   -> POST {endpoint}/invoke  (any agent that speaks JSON-over-HTTP)
    kind = "mcp"    -> an MCP server's tool (see mcp_server.py)
    kind = "a2a"    -> an external A2A (Agent2Agent) agent — JSON-RPC over HTTP, with
                       Agent-Card discovery. The cross-company / cross-vendor transport;
                       the remote agent stays opaque (it exposes skills, not internals).

Two directions, so the brain is never only reactive:

    invoke(name, action, args)   brain  -> agent   (call out / proactively intervene)
    ingest(signal)               agent  -> brain   (push a memory/observation in)

Adding a new agent = one register() call. Nothing in the core changes.
"""
from __future__ import annotations

import time as _time
from typing import Any, Awaitable, Callable, Optional

from .auth import mint_secret, verify_secret
from .memory import Memories
from .store import Store, now

# A local handler: async (action, args) -> result dict
LocalHandler = Callable[[str, dict], Awaitable[dict]]

# P1-3 ecosystem seams. None of these are required (defaults = off), so the
# zero-dep single-tenant path is unchanged; production wires them in.
#   RateLimiter   : per-capability admission control. acquire(name) -> bool.
#   Tracer        : an audit/observability sink (Langfuse etc.). __call__(span).
#   TokenProvider : resolves a bearer for an outbound call (e.g. OAuth2). bearer(cap).
RateLimiter = Callable[[str], Awaitable[bool]]
Tracer = Callable[[dict], Awaitable[None]]


class RateLimitExceeded(Exception):
    """An outbound capability call was refused by the rate limiter."""


class TokenBucket:
    """A zero-dep per-capability token bucket. `capacity` burst, `rate` tokens/sec.

    The default RateLimiter: each capability name gets its own bucket so a chatty
    partner can't starve the others. `clock` is injectable for deterministic tests.
    """

    def __init__(self, capacity: float, rate: float, *,
                 clock: Callable[[], float] = _time.monotonic) -> None:
        self.capacity = float(capacity)
        self.rate = float(rate)
        self.clock = clock
        self._buckets: dict[str, tuple[float, float]] = {}   # name -> (tokens, last_t)

    async def acquire(self, name: str) -> bool:
        t = self.clock()
        tokens, last = self._buckets.get(name, (self.capacity, t))
        tokens = min(self.capacity, tokens + (t - last) * self.rate)   # refill
        if tokens < 1.0:
            self._buckets[name] = (tokens, t)
            return False
        self._buckets[name] = (tokens - 1.0, t)
        return True


class Bus:
    def __init__(self, store: Store, memories: Memories, *,
                 rate_limiter: Optional[RateLimiter] = None,
                 tracer: Optional[Tracer] = None,
                 token_provider: Optional[Any] = None) -> None:
        self.store = store
        self.memories = memories
        self._local: dict[str, LocalHandler] = {}   # name -> in-process skill
        # P1-3 seams (all optional): admission control, audit/trace, OAuth bearer.
        self.rate_limiter = rate_limiter
        self.tracer = tracer
        self.token_provider = token_provider

    # -- registration ------------------------------------------------------- #
    async def register(
        self, name: str, *, kind: str = "http", endpoint: Optional[str] = None,
        manifest: Optional[dict] = None, handler: Optional[LocalHandler] = None,
        mint_key: bool = False,
    ) -> dict:
        """Register an agent/skill. Returns the capability row (+ raw key if minted)."""
        raw_key = None
        key_hash = None
        if mint_key:
            raw_key, key_hash = mint_secret()
        cap = {
            "name": name, "kind": kind, "endpoint": endpoint,
            "manifest": manifest or {}, "key_hash": key_hash, "status": "active",
        }
        await self.store.put_capability(cap)
        if kind == "local" and handler is not None:
            self._local[name] = handler
        out = dict(cap)
        if raw_key:
            out["key"] = raw_key                      # shown once
        return out

    def register_local(self, name: str, handler: LocalHandler, manifest: dict) -> None:
        """Convenience for built-in skills wired at boot (sync)."""
        self._local[name] = handler

    async def capabilities(self) -> list[dict]:
        return await self.store.list_capabilities()

    # -- brain -> agent : call out / proactively intervene ------------------ #
    async def invoke(self, name: str, action: str, args: Optional[dict] = None) -> dict:
        args = args or {}
        cap = await self.store.get_capability(name)
        if not cap or cap.get("status") != "active":
            raise KeyError(f"unknown or inactive capability: {name}")
        # admission control first (P1-3): a rate-limited call is audited and refused
        # before any work / network — one chatty partner can't starve the rest.
        if self.rate_limiter is not None and not await self.rate_limiter.acquire(name):
            await self._trace({"capability": name, "action": action,
                               "ok": False, "error": "rate_limited", "ms": 0.0})
            raise RateLimitExceeded(f"rate limit exceeded for capability {name!r}")
        t0 = _time.perf_counter()
        try:
            result = await self._dispatch(cap, name, action, args)
        except Exception as e:                       # trace the failure, then re-raise
            await self._trace({"capability": name, "action": action, "ok": False,
                               "error": str(e), "ms": (_time.perf_counter() - t0) * 1000})
            raise
        await self._trace({"capability": name, "action": action, "ok": True,
                           "ms": (_time.perf_counter() - t0) * 1000})
        return result

    async def _dispatch(self, cap: dict, name: str, action: str, args: dict) -> dict:
        kind = cap.get("kind", "http")
        if kind == "local":
            handler = self._local.get(name)
            if handler is None:
                raise KeyError(f"local capability '{name}' has no handler in this process")
            return await handler(action, args)
        if kind == "http":
            return await self._invoke_remote(cap, action, args)
        if kind == "mcp":
            return await self._invoke_mcp(cap, action, args)
        if kind == "a2a":
            return await self._invoke_a2a(cap, action, args)
        raise ValueError(f"unsupported capability kind: {kind}")

    async def _trace(self, span: dict) -> None:
        # audit/observability sink. Tracing must NEVER break the call it observes.
        if self.tracer is None:
            return
        try:
            await self.tracer(span)
        except Exception:
            pass

    async def _bearer(self, cap: dict) -> Optional[str]:
        # resolve the outbound bearer: a TokenProvider (e.g. OAuth2 client-credentials,
        # rotatable per partner) takes precedence; otherwise a static manifest token.
        if self.token_provider is not None:
            tok = await self.token_provider.bearer(cap)
            if tok:
                return tok
        return (cap.get("manifest") or {}).get("auth_token")

    async def _invoke_remote(self, cap: dict, action: str, args: dict) -> dict:
        import httpx  # lazy
        endpoint = cap.get("endpoint")
        if not endpoint:
            raise ValueError(f"capability '{cap['name']}' has no endpoint")
        url = endpoint.rstrip("/") + "/invoke"
        payload = {"action": action, "args": args}
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(url, json=payload)
            r.raise_for_status()
            return r.json()

    async def _invoke_mcp(self, cap: dict, action: str, args: dict) -> dict:
        """Call `action` as a TOOL on a real MCP server (streamable HTTP).

        The capability's endpoint is the server URL (e.g. https://x.example/mcp).
        The result is normalised to {"ok", "content", "structured"?} so callers
        treat MCP capabilities exactly like local/http ones.
        """
        try:
            from mcp import ClientSession                          # lazy; optional
            from mcp.client.streamable_http import streamablehttp_client
        except ImportError as e:
            raise RuntimeError(
                "kind='mcp' needs the MCP SDK: pip install 'neuroagi-core[mcp]'"
            ) from e
        endpoint = cap.get("endpoint")
        if not endpoint:
            raise ValueError(f"capability '{cap['name']}' has no endpoint")
        async with streamablehttp_client(endpoint) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(action, args)
        out: dict = {
            "ok": not result.isError,
            "content": [c.text for c in result.content
                        if getattr(c, "text", None) is not None],
        }
        if result.structuredContent is not None:
            out["structured"] = result.structuredContent
        return out

    async def _invoke_a2a(self, cap: dict, action: str, args: dict) -> dict:
        """Call a skill on an external A2A (Agent2Agent) agent — JSON-RPC over HTTP.

        `action` is the remote skill id; `args` its input. The capability's
        `endpoint` is the agent's base URL (serving /.well-known/agent-card.json);
        we discover its JSON-RPC url from the card, then `message/send` a DataPart
        of {skill, args}. Zero-dependency: stdlib urllib, off the loop in a thread.
        """
        import asyncio
        endpoint = cap.get("endpoint")
        if not endpoint:
            raise ValueError(f"capability '{cap['name']}' has no endpoint")
        # bearer resolved via the provider seam (OAuth2 client-credentials, rotatable)
        # or the static manifest token — see _bearer.
        token = await self._bearer(cap)
        return await asyncio.to_thread(_a2a_call_sync, endpoint, action, args, token)

    # -- agent -> brain : push a signal in ---------------------------------- #
    async def ingest(self, signal: dict) -> dict:
        """An agent pushes an observation/memory into the brain.

        If `source` names a registered capability that minted a key, the
        signal must carry that key in `signal["key"]` — a remote agent cannot
        be impersonated. Sources without a minted key are unaffected.
        """
        src = signal.get("source", "agent")
        cap = await self.store.get_capability(src)
        if cap and cap.get("key_hash"):
            if not verify_secret(signal.get("key"), cap["key_hash"]):
                raise PermissionError(f"ingest as '{src}' requires its capability key")
        m = await self.memories.remember(
            subject=signal["subject"],
            body=signal.get("body", {}),
            kind=signal.get("kind", "observation"),
            tags=signal.get("tags", []),
            audience=signal.get("audience", []),
            source=signal.get("source", "agent"),
            salience=signal.get("salience", 0.5),
            idem=signal.get("idem"),
        )
        return {"ok": True, "memory_id": m.id}


# -- A2A client transport (zero-dep; stdlib only) --------------------------- #
def _a2a_call_sync(endpoint: str, skill_id: str, args: dict,
                   token: Optional[str] = None) -> dict:
    """Discover an A2A agent's card, then `message/send` a {skill, args} DataPart.

    Synchronous (urllib) so it stays dependency-free; the bus runs it in a worker
    thread. If `token` is given it travels as `Authorization: Bearer <token>` on
    the call (discovery stays unauthenticated). Returns the remote skill's
    DataPart payload (normalised to a dict); 401/HTTP errors come back as
    {"ok": False, "error": ...} rather than raising.
    """
    import json
    import urllib.error
    import urllib.request
    import uuid

    base = endpoint.rstrip("/")
    card_url = base + "/.well-known/agent-card.json"
    with urllib.request.urlopen(card_url, timeout=30) as r:        # discovery (public)
        card = json.loads(r.read().decode())
    rpc_url = card.get("url") or (base + "/")

    rpc = {
        "jsonrpc": "2.0", "id": uuid.uuid4().hex, "method": "message/send",
        "params": {"message": {
            "role": "user", "messageId": uuid.uuid4().hex, "kind": "message",
            "parts": [{"kind": "data", "data": {"skill": skill_id, "args": args}}],
        }},
    }
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(rpc_url, data=json.dumps(rpc).encode(), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            resp = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:                            # e.g. 401 unauthorized
        try:
            return {"ok": False, "error": json.loads(e.read().decode()).get("error", str(e))}
        except Exception:
            return {"ok": False, "error": f"HTTP {e.code}"}
    if "error" in resp:
        return {"ok": False, "error": resp["error"]}

    result = resp.get("result") or {}
    data = _a2a_extract(result)                                    # Task | Message -> data
    if isinstance(data, dict):
        return data
    return {"ok": True, "result": data}


def _a2a_extract(result: dict):
    """Pull the DataPart payload out of an A2A Task or Message."""
    if not isinstance(result, dict):
        return result
    if result.get("kind") == "task":
        arts = result.get("artifacts") or []
        if arts and arts[0].get("parts"):
            return arts[0]["parts"][0].get("data")
        msg = (result.get("status") or {}).get("message")
        return _a2a_extract(msg) if msg else None
    if result.get("kind") == "message":
        parts = result.get("parts") or []
        return parts[0].get("data") if parts else None
    return result
