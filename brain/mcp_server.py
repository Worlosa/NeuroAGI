"""
mcp_server.py — the brain, exposed as a standard MCP server.

So any MCP-speaking agent or client (Claude, an IDE, another brain) can use the
brain as a set of tools, with no bespoke SDK:

    remember / recall / forget / invoke / register_agent / list_capabilities

Run:  python -m brain.mcp_server      (requires the `mcp` package)

This is the decoupling story: the brain speaks MCP outward, and registers other
MCP servers as capabilities inward — same lightweight paradigm both directions.
"""
from __future__ import annotations

import asyncio
import os
from typing import Optional

from .capabilities import todo
from .core import Brain
from .store import InMemoryStore, PostgresStore

_brain: Optional[Brain] = None


async def get_brain() -> Brain:
    global _brain
    if _brain is None:
        dsn = os.environ.get("DATABASE_URL")
        store = (await PostgresStore(dsn, schema=os.environ.get("BRAIN_DB_SCHEMA")).connect()
                 if dsn else InMemoryStore())
        _brain = Brain(store, subject=os.environ.get("BRAIN_SUBJECT", "owner"))
        await todo.install(_brain)
    return _brain


def build():
    from mcp.server.fastmcp import FastMCP  # lazy; optional dependency

    mcp = FastMCP("neuroagi-core")

    @mcp.tool()
    async def remember(body: dict, kind: str = "note", tags: list[str] = [],
                       source: str = "agent", salience: float = 0.5) -> dict:
        """Store any information in the brain."""
        b = await get_brain()
        m = await b.remember(body, kind=kind, tags=tags, source=source, salience=salience)
        return m.to_dict()

    @mcp.tool()
    async def recall(query: str = "", kind: str = "", limit: int = 20) -> list:
        """Recall what the brain still holds, ranked by how alive it is."""
        b = await get_brain()
        rows = await b.recall(query=query or None, kind=kind or None, limit=limit)
        return [m.to_dict() for m in rows]

    @mcp.tool()
    async def invoke(name: str, action: str, args: dict = {}) -> dict:
        """Have the brain call a registered agent/skill (brain -> agent)."""
        b = await get_brain()
        return await b.bus.invoke(name, action, args)

    @mcp.tool()
    async def register_agent(name: str, endpoint: str, manifest: dict = {},
                             kind: str = "http") -> dict:
        """Register an external agent/skill the brain can call."""
        b = await get_brain()
        return await b.bus.register(name, kind=kind, endpoint=endpoint, manifest=manifest)

    @mcp.tool()
    async def list_capabilities() -> list:
        """List registered agents/skills."""
        b = await get_brain()
        return await b.bus.capabilities()

    return mcp


def main() -> None:
    build().run()


if __name__ == "__main__":
    main()
