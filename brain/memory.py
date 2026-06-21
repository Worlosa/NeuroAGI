"""
memory.py — store anything, recall what matters, forget the rest.

The whole memory model is three ideas:

  remember(...)   append ANY information to the log.
  recall(...)     read back, ranked by how "alive" a memory still is.
  forgetting      salience decays with time; recalling/reinforcing keeps it alive;
                  below a floor it is forgotten (kept for audit, excluded from recall).

Forgetting is a deterministic function of time — no LLM, no magic:

    effective(m, t) = m.salience * exp(-LAMBDA * age_days_since_last_seen)

This is "use it or lose it": every recall touches `last_seen_at`, so memories you
keep using stay sharp and the rest fade on their own.
"""
from __future__ import annotations

import math
from dataclasses import replace
from typing import Optional, Protocol, runtime_checkable

from .store import Memory, Store, now

# half-life ~14 days: a memory left untouched loses half its salience in two weeks.
LAMBDA = math.log(2) / 14.0          # per day
FLOOR = 0.05                         # below this effective salience => forgotten
DAY = 86400.0


@runtime_checkable
class Embedder(Protocol):
    """The one-method seam for semantic recall (P1-1).

    A text -> vector function. The zero-dep default (cortex.semantic.HashEmbedder)
    catches surface paraphrase; swap in any embedding-API client with the same
    `.embed` to get true synonymy ("换工作" ~ "跳槽"). The core never imports the
    embedder — it is injected, so the kernel stays dependency-free.
    """
    def embed(self, text: str) -> list[float]: ...


def _project(m: Memory, fields: Optional[list[str]]) -> Memory:
    """Field-level consent (P2-3): a grantee reached ONLY through a field-scoped
    grant sees a COPY of the memory whose body is narrowed to the granted keys.

    `fields is None` = the grant shares the whole body (no projection). The copy
    keeps id/kind/tags/timestamps; only body is trimmed. Never mutates the stored
    memory — recall reinforcement goes through store.touch, not update.
    """
    if fields is None:
        return m
    allowed = {k: m.body[k] for k in fields if k in m.body}
    return replace(m, body=allowed)


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    return dot / (na * nb) if na and nb else 0.0


def _text_of(body: dict) -> str:
    return str(body.get("text") or body)


def effective_salience(m: Memory, t: Optional[float] = None) -> float:
    t = t if t is not None else now()
    age_days = max(0.0, (t - m.last_seen_at) / DAY)
    return m.salience * math.exp(-LAMBDA * age_days)


def forget_due_at(salience: float, last_seen_at: float) -> float:
    """The wall-clock instant at which a memory's effective salience crosses FLOOR.

    Decay is monotonic in time, so "below the floor" has a single threshold time
    that depends only on (salience, last_seen_at). Materialising THIS value lets
    the forgetting sweep be an indexed range scan + set UPDATE instead of pulling
    every row back to Python to score it (P1-2). It is the analytic inverse of
    `effective_salience`: solving salience*exp(-LAMBDA*age) = FLOOR for age.
    """
    if salience <= FLOOR:
        return last_seen_at                     # already at/below the floor
    return last_seen_at + DAY * math.log(salience / FLOOR) / LAMBDA


class Memories:
    def __init__(self, store: Store, embedder: Optional[Embedder] = None) -> None:
        self.store = store
        # optional: when set, remember() derives an embedding and recall() ranks
        # by semantic similarity x aliveness instead of substring match (P1-1).
        self.embedder = embedder

    # -- store anything ----------------------------------------------------- #
    async def remember(
        self, subject: str, body: dict, *, kind: str = "note",
        tags: Optional[list[str]] = None, audience: Optional[list[str]] = None,
        source: str = "self", salience: float = 0.5,
        happened_at: Optional[float] = None, idem: Optional[str] = None,
    ) -> Memory:
        m = Memory(
            subject=subject, kind=kind, body=body or {}, tags=tags or [],
            audience=audience or [],            # who else may read it ("*" = public)
            source=source, salience=max(0.0, min(1.0, salience)),
            happened_at=happened_at if happened_at is not None else now(),
            idem=idem,
        )
        if self.embedder is not None:           # derive the (recomputable) vector
            m.embedding = self.embedder.embed(_text_of(m.body))
        return await self.store.add(m)

    # -- recall what still matters ----------------------------------------- #
    async def recall(
        self, scopes, *, query: Optional[str] = None, kind: Optional[str] = None,
        tags: Optional[list[str]] = None, limit: int = 20,
        reinforce_on_recall: bool = True, t: Optional[float] = None,
    ) -> list[Memory]:
        # `scopes` is who you can read as: a single subject, or a list = your own
        # scope + any shared spaces / other users that have shared with you.
        if isinstance(scopes, str):
            scopes = [scopes]
        t = t if t is not None else now()
        scored: list[tuple[float, Memory]] = []
        if self.embedder is not None and query:
            # SEMANTIC path (P1-1): the store does vector nearest-neighbour to
            # pick a bounded candidate set (an ANN index in Postgres, not a 2000-row
            # scan back into Python), then we rank by similarity x aliveness — so
            # decay still governs and a forgotten/faded memory can never resurface.
            qv = self.embedder.embed(query)
            cands = await self.store.search(scopes, qv, kind=kind, tags=tags, limit=300)
            for m in cands:
                eff = effective_salience(m, t)
                if eff < FLOOR:
                    continue
                sim = _cosine(qv, m.embedding or [])
                if sim <= 0.0:
                    continue
                scored.append((sim * eff, m))
        else:
            # LEXICAL path: rank the visible window by decay; optional substring
            # filter. Candidate window is ranked by raw salience in the store so a
            # high-value but not-recently-seen memory survives before decay scoring.
            rows = await self.store.visible(scopes, kind=kind, tags=tags, limit=2000)
            q = (query or "").lower()
            for m in rows:
                eff = effective_salience(m, t)
                if eff < FLOOR:
                    continue
                if q:                               # cheap lexical match
                    hay = (str(m.body) + " " + " ".join(m.tags) + " " + m.kind).lower()
                    if q not in hay:
                        continue
                scored.append((eff, m))
        scored.sort(key=lambda x: x[0], reverse=True)
        top = [m for _, m in scored[:limit]]
        if reinforce_on_recall:
            for m in top:                            # use it or lose it
                m.last_seen_at = t
                await self.store.touch(m.id, t)      # recency only, never the body
        # field-level consent (P2-3): a memory reached ONLY via a field-scoped
        # grant (not owned, not in your audience/public) is projected to its
        # granted keys. The common owner/audience path returns the full memory
        # and never pays for grants_for.
        readable = set(scopes) | {"*"}
        restricted = [m for m in top
                      if m.subject not in scopes and not (set(m.audience) & readable)]
        if not restricted:
            return top
        granted = await self.store.grants_for(scopes)
        restricted_ids = {m.id for m in restricted}
        return [_project(m, granted.get(m.id)) if m.id in restricted_ids else m
                for m in top]

    # -- keep a memory alive ----------------------------------------------- #
    async def reinforce(self, mid: int, amount: float = 0.2) -> Optional[Memory]:
        m = await self.store.get(mid)
        if not m:
            return None
        m.salience = min(1.0, m.salience + amount)
        m.last_seen_at = now()
        await self.store.update(m)
        return m

    # -- forget on purpose -------------------------------------------------- #
    async def forget(self, mid: int) -> Optional[Memory]:
        m = await self.store.get(mid)
        if not m:
            return None
        m.forgotten_at = now()
        await self.store.update(m)
        return m

    # -- the natural forgetting sweep (run on the heartbeat) --------------- #
    async def decay_sweep(self, subject: str, t: Optional[float] = None) -> int:
        # one scope. Delegates to the store's set-based sweep over the materialised
        # `forget_due_at` (P1-2): no per-row scoring round-trip to Python.
        t = t if t is not None else now()
        return await self.store.forget_expired(t, subjects=[subject])

    # -- forget the stale across EVERY scope (multi-user heartbeat) --------- #
    async def decay_sweep_all(self, t: Optional[float] = None) -> int:
        # the multi-tenant heartbeat: ALL scopes in ONE indexed set UPDATE instead
        # of N per-subject scans (the old loop was O(subjects) round-trips).
        t = t if t is not None else now()
        return await self.store.forget_expired(t, subjects=None)
