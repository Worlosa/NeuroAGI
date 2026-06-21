"""
core.py — the Brain: a thin object that wires memory + bus + a heartbeat.

The entire brain is ~3 collaborators over one Store:
    memories  : remember / recall / forget
    bus       : register agents/skills, invoke (out), ingest (in)
    watchers  : functions run on every heartbeat -> proactive intervention

That's it. Everything human-useful (todo, reminders, any agent) is added as a
capability + (optionally) a watcher, without touching this file.
"""
from __future__ import annotations

from typing import Awaitable, Callable, Optional

from .bus import Bus
from .memory import Embedder, Memories
from .store import Memory, Store

# A watcher inspects the brain on each heartbeat and may act proactively.
Watcher = Callable[["Brain"], Awaitable[None]]


class Brain:
    def __init__(self, store: Store, subject: str = "owner",
                 reads: Optional[list[str]] = None,
                 embedder: Optional[Embedder] = None) -> None:
        self.store = store
        self.subject = subject                 # this brain's owner scope
        self.reads = reads or []               # extra scopes it may read (shared spaces)
        # optional semantic-recall seam (P1-1): inject any .embed(text)->vector;
        # left None, recall stays on the zero-dep lexical/decay path.
        self.memories = Memories(store, embedder=embedder)
        self.bus = Bus(store, self.memories)
        self.watchers: list[Watcher] = []

    # -- memory passthroughs (the everyday surface) ------------------------- #
    async def remember(self, body: dict, **kw) -> Memory:
        target = kw.pop("subject", None) or self.subject
        if target != self.subject and not await self._can_write(target):
            raise PermissionError(
                f"{self.subject!r} may not write to scope {target!r}")
        return await self.memories.remember(subject=target, body=body, **kw)

    async def _can_write(self, space: str) -> bool:
        # writing into a scope that is not your own requires writer/admin
        # membership of that shared space (P0-3): knowing the name is not enough.
        return (await self.store.role_of(space, self.subject)) in ("writer", "admin")

    async def recall(self, **kw) -> list[Memory]:
        # by default you read your own scope + every shared space you're in
        kw.setdefault("scopes", [self.subject, *self.reads])
        return await self.memories.recall(**kw)

    async def ingest(self, signal: dict) -> dict:
        """Push an inbound signal in AS this brain's authenticated owner.

        The owner scope is `self.subject`, decided at the server boundary by
        the authenticator — a caller may not self-report `subject` to write into
        someone else's brain (P0-1). The capability key check still applies
        inside the bus, so an agent also cannot be impersonated.
        """
        return await self.bus.ingest({**signal, "subject": self.subject})

    async def _can_manage(self, mid: int) -> bool:
        # you may only forget/reinforce memories in scopes you participate in,
        # so a caller cannot mutate another user's private memory by guessing its id.
        m = await self.store.get(mid)
        return m is not None and m.subject in (self.subject, *self.reads)

    async def forget(self, mid: int):
        if not await self._can_manage(mid):
            return None
        return await self.memories.forget(mid)

    async def reinforce(self, mid: int, amount: float = 0.2):
        if not await self._can_manage(mid):
            return None
        return await self.memories.reinforce(mid, amount)

    # -- shared spaces: membership = the right to write (P0-3) -------------- #
    async def create_space(self, space: str, *, role: str = "admin") -> None:
        """Create/join a shared space; the creator becomes its admin by default."""
        await self.store.add_member(space, self.subject, role)

    async def add_member(self, space: str, subject: str, role: str = "writer") -> None:
        """Add a member to a space. Only an admin of the space may do this."""
        if (await self.store.role_of(space, self.subject)) != "admin":
            raise PermissionError(f"{self.subject!r} is not an admin of {space!r}")
        await self.store.add_member(space, subject, role)

    async def remove_member(self, space: str, subject: str) -> None:
        """Remove a member from a space. Admin only."""
        if (await self.store.role_of(space, self.subject)) != "admin":
            raise PermissionError(f"{self.subject!r} is not an admin of {space!r}")
        await self.store.remove_member(space, subject)

    async def members(self, space: str) -> list[dict]:
        return await self.store.members(space)

    # -- revocable sharing: a grant you can take back (P0-4) ---------------- #
    async def share(self, mid: int, grantee: str, *,
                    fields: Optional[list[str]] = None) -> Optional[Memory]:
        """Grant `grantee` read access to one memory. Revocable, unlike audience.

        Only the owner of the memory's scope (or an admin of a shared space it
        lives in) may share it — you cannot re-share a memory you only read.
        """
        m = await self.store.get(mid)
        if m is None or not await self._can_share(m):
            return None
        await self.store.grant(mid, grantee, fields)
        return m

    async def revoke(self, mid: int, grantee: str) -> Optional[Memory]:
        """Revoke a previously granted share. The grantee stops seeing it;
        other readers and other grantees are unaffected (P0-4)."""
        m = await self.store.get(mid)
        if m is None or not await self._can_share(m):
            return None
        await self.store.revoke(mid, grantee)
        return m

    async def _can_share(self, m: Memory) -> bool:
        if m.subject == self.subject:
            return True
        # an admin of the shared space the memory lives in may also share it
        return (await self.store.role_of(m.subject, self.subject)) == "admin"

    # -- proactive intervention -------------------------------------------- #
    def watch(self, fn: Watcher) -> Watcher:
        """Register a heartbeat reactor. Usable as a decorator."""
        self.watchers.append(fn)
        return fn

    async def tick(self, subject: Optional[str] = None,
                   t: Optional[float] = None) -> dict:
        """One heartbeat: forget the stale, then let watchers act proactively.

        `t` injects simulated time into the decay sweep — the same `t=`
        convention the rest of the core uses. Watchers carry their own clock.
        """
        subj = subject or self.subject
        forgotten = await self.memories.decay_sweep(subj, t=t)
        for w in self.watchers:
            try:
                await w(self)
            except Exception as e:                    # one bad watcher never stalls the brain
                await self.remember(
                    {"watcher": getattr(w, "__name__", str(w)), "error": str(e)},
                    kind="error", source="brain", salience=0.3,
                )
        return {"forgotten": forgotten, "watchers": len(self.watchers)}
