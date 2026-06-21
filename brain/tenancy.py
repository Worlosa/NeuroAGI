"""
tenancy.py — one process, many brains.

The kernel `Brain` is already a per-subject *view* over a shared `Store`
(isolation is the store's job, proven by test_b1_isolation). What used to be
single-tenant was the RUNTIME: a server bound ONE subject (BRAIN_SUBJECT) for
its whole life. Tenancy replaces that with a registry:

    authenticate a request  ->  the Brain for THAT subject (built once, cached)

all over the same Store, so a single process serves N users without their data
ever crossing. Identity is resolved at the edge by an `Authenticator`; the
caller never names its own subject (P0-1). The heartbeat sweeps EVERY active
subject (P0-2) instead of a single hard-coded one.

`builder` lets a host construct a richer Brain per subject (e.g. with `reads`
for the shared spaces that subject belongs to); the default is a plain view.
"""
from __future__ import annotations

from typing import Awaitable, Callable, Optional

from .auth import Authenticator, OpenAuth
from .core import Brain
from .store import Store

BrainBuilder = Callable[[str], Brain]


class Unauthenticated(PermissionError):
    """Raised when a token resolves to no subject — the edge should answer 401."""


class Tenancy:
    def __init__(self, store: Store, auth: Optional[Authenticator] = None,
                 *, builder: Optional[BrainBuilder] = None) -> None:
        self.store = store
        self.auth = auth or OpenAuth()
        self._builder = builder
        self._brains: dict[str, Brain] = {}

    # -- identity ----------------------------------------------------------- #
    async def subject_for(self, token: Optional[str]) -> Optional[str]:
        return await self.auth.subject_for(token)

    async def resolve(self, token: Optional[str]) -> Brain:
        """Token -> the authenticated subject's Brain. Raises if unauthenticated."""
        subject = await self.subject_for(token)
        if subject is None:
            raise Unauthenticated("unauthenticated")
        return self.brain_for(subject)

    # -- per-subject brains ------------------------------------------------- #
    def brain_for(self, subject: str) -> Brain:
        b = self._brains.get(subject)
        if b is None:
            b = self._builder(subject) if self._builder else Brain(self.store, subject=subject)
            self._brains[subject] = b
        return b

    def active(self) -> list[str]:
        return sorted(self._brains)

    # -- multi-tenant heartbeat -------------------------------------------- #
    async def subjects(self) -> list[str]:
        """Every subject worth ticking: those we've served + those with data."""
        return sorted(set(self._brains) | set(await self.store.subjects()))

    async def decay_all(self, t: Optional[float] = None) -> int:
        """Forget the stale across EVERY subject in one sweep."""
        # delegate to the kernel's multi-subject sweep (one Brain is enough; the
        # sweep iterates the store's subjects itself).
        any_brain = self.brain_for(next(iter(self._brains), "owner"))
        return await any_brain.memories.decay_sweep_all(t=t)

    async def tick_all(self, t: Optional[float] = None) -> dict:
        """Run one heartbeat for every active subject; watchers stay per-brain."""
        out: dict[str, dict] = {}
        for s in await self.subjects():
            out[s] = await self.brain_for(s).tick(t=t)
        return out
