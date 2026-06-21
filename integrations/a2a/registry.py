"""
registry.py — an A2A discovery catalog (P1-3).

Today an external agent is wired in by hand: you must already know its URL and call
`bus.register(name, kind="a2a", endpoint=...)`. That doesn't scale to an ecosystem.
A registry catalogs many Agent Cards and lets the brain DISCOVER partners by what
they can do — "who can transcribe audio?", "anyone tagged `calendar`?" — then wire
the chosen one onto the bus in one call.

Zero-dependency: cards are plain dicts (see protocol.agent_card). Fetching a card
over HTTP reuses the same stdlib discovery the bus client uses, and is injectable
(`fetch`) so the catalog is testable without a network.

    reg = AgentRegistry()
    reg.add(card)                          # or: await reg.add_from_url(base_url)
    reg.discover(tag="calendar")           # -> [cards] by capability/tag/skill/text
    await reg.wire(bus, "scheduler")       # register the chosen agent as kind="a2a"
"""
from __future__ import annotations

from typing import Awaitable, Callable, Optional


class AgentRegistry:
    def __init__(self) -> None:
        self._cards: dict[str, dict] = {}        # name -> Agent Card

    def add(self, card: dict) -> dict:
        """Catalog an Agent Card (idempotent by name)."""
        self._cards[card["name"]] = card
        return card

    async def add_from_url(self, base_url: str, *,
                           fetch: Optional[Callable[[str], Awaitable[dict]]] = None) -> dict:
        """Discover and catalog an agent from its well-known card URL."""
        card = await (fetch or self._http_card)(base_url)
        return self.add(card)

    def get(self, name: str) -> Optional[dict]:
        return self._cards.get(name)

    def all(self) -> list[dict]:
        return list(self._cards.values())

    def discover(self, *, tag: Optional[str] = None, skill: Optional[str] = None,
                 q: Optional[str] = None) -> list[dict]:
        """Find cataloged agents by skill tag, skill id, and/or free-text query.

        Filters are ANDed; omit all to list everything. Matching is case-insensitive
        for the text query and exact for tag/skill id.
        """
        out = []
        for card in self._cards.values():
            skills = card.get("skills") or []
            if tag is not None and not any(tag in (s.get("tags") or []) for s in skills):
                continue
            if skill is not None and not any(s.get("id") == skill for s in skills):
                continue
            if q is not None:
                hay = " ".join([card.get("name", ""), card.get("description", "")]
                               + [f"{s.get('name','')} {s.get('description','')}"
                                  for s in skills]).lower()
                if q.lower() not in hay:
                    continue
            out.append(card)
        return out

    async def wire(self, bus, name: str, *, manifest: Optional[dict] = None,
                   mint_key: bool = False) -> dict:
        """Register a cataloged agent onto a bus as a kind='a2a' capability.

        `manifest` carries auth (a static `auth_token`, or an `oauth` block for the
        OAuth2 provider) and merges over the card's advertised metadata.
        """
        card = self._cards.get(name)
        if card is None:
            raise KeyError(f"no agent named {name!r} in the registry")
        meta = {"description": card.get("description", ""),
                "skills": card.get("skills", [])}
        meta.update(manifest or {})
        return await bus.register(name, kind="a2a", endpoint=card["url"],
                                  manifest=meta, mint_key=mint_key)

    @staticmethod
    async def _http_card(base_url: str) -> dict:
        import asyncio
        import json
        import urllib.request

        def _get() -> dict:
            url = base_url.rstrip("/") + "/.well-known/agent-card.json"
            with urllib.request.urlopen(url, timeout=30) as r:
                return json.loads(r.read().decode())

        return await asyncio.to_thread(_get)
