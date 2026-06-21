"""
oauth.py — OAuth2 client-credentials for outbound A2A calls (P1-3).

Per-partner static bearers don't scale across an ecosystem: you can't rotate them
without redeploying, and a leak is forever. The client-credentials grant fixes
both — each partner company holds a rotatable (client_id, client_secret); the
brain exchanges them for a short-lived access token at the partner's token
endpoint and caches it until just before expiry.

This is a `TokenProvider` for the bus: `bus.token_provider = OAuth2ClientCredentials()`.
A capability opts in by carrying its grant config in the manifest:

    manifest = {"oauth": {"token_url": "...", "client_id": "...",
                          "client_secret": "...", "scope": "recall"}}

Capabilities WITHOUT an `oauth` block return None here, so the bus falls back to a
static `manifest.auth_token` — old registrations keep working untouched.

The network call is injectable (`fetch`) so it is testable without a server and so
the transport (httpx, here) never leaks into the core.
"""
from __future__ import annotations

import time
from typing import Awaitable, Callable, Optional

# fetch: (oauth_config) -> {"access_token": str, "expires_in": number}
Fetch = Callable[[dict], Awaitable[dict]]


class OAuth2ClientCredentials:
    def __init__(self, *, fetch: Optional[Fetch] = None,
                 clock: Callable[[], float] = time.time, skew: float = 30.0) -> None:
        self._fetch = fetch or self._http_fetch
        self._clock = clock
        self._skew = skew                                   # refresh this many secs early
        self._cache: dict[tuple, tuple[str, float]] = {}    # key -> (token, expires_at)

    async def bearer(self, cap: dict) -> Optional[str]:
        oauth = (cap.get("manifest") or {}).get("oauth")
        if not oauth:
            return None                                     # not OAuth -> static fallback
        # the secret is part of the key so rotating it forces a fresh exchange.
        key = (oauth.get("token_url"), oauth.get("client_id"),
               oauth.get("scope"), oauth.get("client_secret"))
        now = self._clock()
        hit = self._cache.get(key)
        if hit and hit[1] - self._skew > now:
            return hit[0]                                   # still valid, reuse
        tok = await self._fetch(oauth)
        access = tok["access_token"]
        expires_at = now + float(tok.get("expires_in", 3600))
        self._cache[key] = (access, expires_at)
        return access

    @staticmethod
    async def _http_fetch(oauth: dict) -> dict:
        import httpx  # lazy: the core stays dependency-free
        data = {"grant_type": "client_credentials",
                "client_id": oauth["client_id"],
                "client_secret": oauth["client_secret"]}
        if oauth.get("scope"):
            data["scope"] = oauth["scope"]
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post(oauth["token_url"], data=data)
            r.raise_for_status()
            return r.json()
