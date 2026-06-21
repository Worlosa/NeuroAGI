"""
store.py — the only persistence concern.

A brain is, at bottom, ONE append-only log of memories plus a tiny registry of
capabilities. Storage is deliberately pluggable so the core logic never depends
on a database:

  - InMemoryStore  : zero-setup, for the quickstart / tests / a single process.
  - PostgresStore  : production, JSONB + (optional) pgvector, same interface.

Everything else in the brain is a pure function over a Store.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any, Optional, Protocol, runtime_checkable


def now() -> float:
    return time.time()


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    return dot / (na * nb) if na and nb else 0.0


@dataclass
class Memory:
    """One row in the append-only log = ANY piece of information."""
    subject: str                    # the owner SCOPE: a user id OR a shared-space id
    kind: str = "note"              # note | observation | fact | todo | intent | ...
    body: dict = field(default_factory=dict)   # arbitrary JSON payload
    tags: list[str] = field(default_factory=list)
    # extra scopes that may also READ this memory besides `subject`.
    # a scope is another user id, a shared-space id, or "*" (public).
    audience: list[str] = field(default_factory=list)
    source: str = "self"            # which agent/capability wrote it
    salience: float = 0.5           # 0..1, drives forgetting
    happened_at: float = field(default_factory=now)   # when it happened (event time)
    created_at: float = field(default_factory=now)    # when we recorded it
    last_seen_at: float = field(default_factory=now)  # last reinforced/recalled
    forgotten_at: Optional[float] = None              # soft-forgotten (kept for audit)
    idem: Optional[str] = None      # idempotency key for safe re-ingest
    id: Optional[int] = None        # assigned by the store
    # derived semantic vector (P1-1): a pure function of the body text, recomputable
    # and never authoritative. None unless an embedder is wired into Memories.
    embedding: Optional[list[float]] = None

    def to_dict(self) -> dict:
        return {
            "id": self.id, "subject": self.subject, "kind": self.kind,
            "body": self.body, "tags": self.tags, "audience": self.audience,
            "source": self.source, "salience": round(self.salience, 4),
            "happened_at": self.happened_at, "created_at": self.created_at,
            "last_seen_at": self.last_seen_at, "forgotten_at": self.forgotten_at,
            "idem": self.idem,
        }


@runtime_checkable
class Store(Protocol):
    async def add(self, m: Memory) -> Memory: ...
    async def get(self, mid: int) -> Optional[Memory]: ...
    async def update(self, m: Memory) -> None: ...
    # bump ONLY last_seen_at (recall reinforcement). Distinct from update() so a
    # field-projected recall view (P2-3) can never write its trimmed body back.
    async def touch(self, mid: int, t: float) -> None: ...
    async def query(
        self, subject: str, kind: Optional[str] = None,
        tags: Optional[list[str]] = None, include_forgotten: bool = False,
        limit: int = 200,
    ) -> list[Memory]: ...
    async def visible(
        self, scopes: list[str], kind: Optional[str] = None,
        tags: Optional[list[str]] = None, limit: int = 500,
    ) -> list[Memory]: ...
    async def search(
        self, scopes: list[str], embedding: list[float], *,
        kind: Optional[str] = None, tags: Optional[list[str]] = None,
        limit: int = 300,
    ) -> list[Memory]: ...
    async def subjects(self) -> list[str]: ...
    # set-based forgetting over a materialised crossing time (P1-2)
    async def forget_expired(
        self, t: float, subjects: Optional[list[str]] = None) -> int: ...
    # shared-space membership (write authz)
    async def add_member(self, space: str, subject: str, role: str = "writer") -> None: ...
    async def role_of(self, space: str, subject: str) -> Optional[str]: ...
    async def members(self, space: str) -> list[dict]: ...
    async def remove_member(self, space: str, subject: str) -> None: ...
    # revocable targeted shares (grants)
    async def grant(self, memory_id: int, grantee: str,
                    fields: Optional[list[str]] = None) -> None: ...
    async def revoke(self, memory_id: int, grantee: str) -> None: ...
    async def grants_for(self, scopes: list[str]) -> dict[int, Optional[list[str]]]: ...
    # capability registry
    async def put_capability(self, cap: dict) -> None: ...
    async def get_capability(self, name: str) -> Optional[dict]: ...
    async def list_capabilities(self) -> list[dict]: ...


# --------------------------------------------------------------------------- #
# In-memory backend — zero dependencies, perfect for `python examples/...`.
# --------------------------------------------------------------------------- #
class InMemoryStore:
    def __init__(self) -> None:
        self._mem: dict[int, Memory] = {}
        self._idem: dict[tuple, int] = {}             # (subject, idem) -> id
        self._caps: dict[str, dict] = {}
        self._members: dict[tuple, str] = {}          # (space, subject) -> role
        self._grants: dict[tuple, dict] = {}          # (memory_id, grantee) -> {fields, revoked_at}
        self._seq = 0

    async def add(self, m: Memory) -> Memory:
        key = (m.subject, m.idem) if m.idem else None
        if key is not None and key in self._idem:     # idempotent re-ingest, PER SUBJECT
            existing = self._mem[self._idem[key]]
            existing.last_seen_at = m.last_seen_at     # match Postgres ON CONFLICT DO UPDATE
            return existing
        self._seq += 1
        m.id = self._seq
        self._mem[m.id] = m
        if key is not None:
            self._idem[key] = m.id
        return m

    async def get(self, mid: int) -> Optional[Memory]:
        return self._mem.get(mid)

    async def update(self, m: Memory) -> None:
        if m.id is not None:
            self._mem[m.id] = m

    async def touch(self, mid, t):
        m = self._mem.get(mid)
        if m is not None:
            m.last_seen_at = t

    async def query(self, subject, kind=None, tags=None, include_forgotten=False, limit=200):
        out = []
        for m in self._mem.values():
            if m.subject != subject:
                continue
            if not include_forgotten and m.forgotten_at is not None:
                continue
            if kind is not None and m.kind != kind:
                continue
            if tags and not set(tags).issubset(set(m.tags)):
                continue
            out.append(m)
        out.sort(key=lambda x: x.last_seen_at, reverse=True)
        return out[:limit]

    async def visible(self, scopes, kind=None, tags=None, limit=500):
        readable = set(scopes) | {"*"}                 # "*"-audience = public
        granted = await self.grants_for(scopes)        # {memory_id: fields|None}, active only
        out = []
        for m in self._mem.values():
            if m.forgotten_at is not None:
                continue
            # visible if you own the scope it lives in, you're in its audience,
            # or an un-revoked grant names one of your scopes
            if (m.subject not in scopes and not (set(m.audience) & readable)
                    and m.id not in granted):
                continue
            if kind is not None and m.kind != kind:
                continue
            if tags and not set(tags).issubset(set(m.tags)):
                continue
            out.append(m)
        # rank candidates by raw salience first so a high-value but not-recently-seen
        # memory is never dropped from the candidate window before decay scoring.
        out.sort(key=lambda x: (x.salience, x.last_seen_at), reverse=True)
        return out[:limit]

    async def search(self, scopes, embedding, *, kind=None, tags=None, limit=300):
        # the ANN candidate stage modelled in pure Python: cosine over every
        # visible memory that has an embedding, nearest first. PostgresStore does
        # the same selection with an ivfflat/hnsw index instead of a full scan.
        cands = await self.visible(scopes, kind=kind, tags=tags, limit=1_000_000)
        scored = [(_cosine(embedding, m.embedding), m)
                  for m in cands if m.embedding]
        scored.sort(key=lambda x: x[0], reverse=True)
        return [m for _, m in scored[:limit]]

    async def subjects(self) -> list[str]:
        return sorted({m.subject for m in self._mem.values() if m.forgotten_at is None})

    async def forget_expired(self, t, subjects=None):
        # the set-based sweep: forget every live memory already past its crossing
        # time. PostgresStore filters this by the `forget_due_at` index; here we
        # compute the same threshold per row (parity, single source of the math).
        from .memory import forget_due_at        # late import: avoids import cycle
        scope = set(subjects) if subjects is not None else None
        n = 0
        for m in self._mem.values():
            if m.forgotten_at is not None:
                continue
            if scope is not None and m.subject not in scope:
                continue
            if forget_due_at(m.salience, m.last_seen_at) < t:
                m.forgotten_at = t
                n += 1
        return n

    async def add_member(self, space, subject, role="writer"):
        self._members[(space, subject)] = role

    async def role_of(self, space, subject):
        return self._members.get((space, subject))

    async def members(self, space):
        return [{"subject": s, "role": r}
                for (sp, s), r in self._members.items() if sp == space]

    async def remove_member(self, space, subject):
        self._members.pop((space, subject), None)

    async def grant(self, memory_id, grantee, fields=None):
        self._grants[(memory_id, grantee)] = {"fields": fields, "revoked_at": None}

    async def revoke(self, memory_id, grantee):
        g = self._grants.get((memory_id, grantee))
        if g is not None:
            g["revoked_at"] = now()

    async def grants_for(self, scopes):
        readable = set(scopes) | {"*"}
        out: dict[int, Optional[list[str]]] = {}
        for (mid, grantee), g in self._grants.items():
            if g["revoked_at"] is not None or grantee not in readable:
                continue
            f = g["fields"]
            if mid not in out:
                out[mid] = list(f) if f is not None else None
            elif out[mid] is not None:             # multiple grants widen toward the full body
                out[mid] = None if f is None else sorted(set(out[mid]) | set(f))
        return out

    async def put_capability(self, cap: dict) -> None:
        self._caps[cap["name"]] = cap

    async def get_capability(self, name: str) -> Optional[dict]:
        return self._caps.get(name)

    async def list_capabilities(self) -> list[dict]:
        return list(self._caps.values())


# --------------------------------------------------------------------------- #
# Postgres backend — same interface, JSONB body, one table. Lazy import so the
# in-memory path needs no asyncpg installed.
# --------------------------------------------------------------------------- #
class PostgresStore:
    def __init__(self, dsn: str, *, schema: Optional[str] = None) -> None:
        self._dsn = dsn
        # optional dedicated schema: pins search_path so a deployment stays isolated
        # from anything else in the same database (e.g. a deprecated brain in `public`).
        # None = use the connection's existing search_path (public) — unchanged default.
        self._schema = schema
        self._pool = None
        self._has_vector = False        # set in connect(): is the pgvector column live?

    async def connect(self) -> "PostgresStore":
        import asyncpg  # lazy
        import os
        # when a dedicated schema is configured, pin every pooled connection's
        # search_path to it (then public/extensions for shared types like vector),
        # and ensure it exists before the DDL runs; unqualified names in schema.sql
        # and every query then resolve to this schema instead of public.
        server_settings = (
            {"search_path": f"{self._schema},public,extensions"} if self._schema else None)
        self._pool = await asyncpg.create_pool(self._dsn, server_settings=server_settings)
        ddl_path = os.path.join(os.path.dirname(__file__), "schema.sql")
        with open(ddl_path, "r") as f:
            ddl = f.read()
        async with self._pool.acquire() as c:
            if self._schema:
                await c.execute(f'create schema if not exists "{self._schema}"')
            await c.execute(ddl)
            # the embedding column only exists where pgvector is installed (the
            # schema adds it guarded); detect once so reads/writes branch cleanly.
            # current_schema() = the schema unqualified DML actually targets.
            self._has_vector = bool(await c.fetchval(
                """select 1 from information_schema.columns
                   where table_name='memory' and column_name='embedding'
                     and table_schema = current_schema()"""))
        return self

    @staticmethod
    def _vec(embedding: Optional[list[float]]) -> Optional[str]:
        # pgvector accepts a textual literal '[a,b,c]' cast to ::vector (no codec
        # registration needed), and NULL when there is no embedding.
        if not embedding:
            return None
        return "[" + ",".join(f"{x:.6f}" for x in embedding) + "]"

    @staticmethod
    def _row(r) -> Memory:
        import json
        body = r["body"]
        if isinstance(body, str):
            body = json.loads(body)
        emb = None
        if "embedding" in r.keys() and r["embedding"] is not None:
            raw = r["embedding"]
            emb = ([float(x) for x in raw.strip("[]").split(",") if x]
                   if isinstance(raw, str) else list(raw))
        return Memory(
            id=r["id"], subject=r["subject"], kind=r["kind"], body=body,
            tags=list(r["tags"]), audience=list(r["audience"]),
            source=r["source"], salience=r["salience"],
            happened_at=r["happened_at"].timestamp(), created_at=r["created_at"].timestamp(),
            last_seen_at=r["last_seen_at"].timestamp(),
            forgotten_at=r["forgotten_at"].timestamp() if r["forgotten_at"] else None,
            idem=r["idem"], embedding=emb,
        )

    async def add(self, m: Memory) -> Memory:
        import json
        from datetime import datetime, timezone
        ts = lambda e: datetime.fromtimestamp(e, tz=timezone.utc)
        cols = ["subject", "kind", "body", "tags", "audience", "source",
                "salience", "happened_at", "created_at", "last_seen_at", "idem"]
        vals = ["$1", "$2", "$3::jsonb", "$4", "$5", "$6", "$7", "$8", "$9", "$10", "$11"]
        args: list[Any] = [m.subject, m.kind, json.dumps(m.body), m.tags, m.audience,
                           m.source, m.salience, ts(m.happened_at), ts(m.created_at),
                           ts(m.last_seen_at), m.idem]
        if self._has_vector:                    # derived vector column, when present
            cols.append("embedding"); vals.append(f"${len(args) + 1}::vector")
            args.append(self._vec(m.embedding))
        sql = (f"insert into memory ({','.join(cols)}) values ({','.join(vals)}) "
               "on conflict (subject, idem) do update set last_seen_at = excluded.last_seen_at "
               "returning *")
        async with self._pool.acquire() as c:
            row = await c.fetchrow(sql, *args)
        return self._row(row)

    async def get(self, mid: int) -> Optional[Memory]:
        async with self._pool.acquire() as c:
            r = await c.fetchrow("select * from memory where id=$1", mid)
        return self._row(r) if r else None

    async def update(self, m: Memory) -> None:
        # body/tags ARE written back: schedules advance last_run/fired and
        # hypotheses accumulate evidence by mutating body. audience is NOT
        # written back on purpose (share revocation is a separate design).
        import json
        from datetime import datetime, timezone
        ts = lambda e: datetime.fromtimestamp(e, tz=timezone.utc) if e else None
        sets = ["body=$2::jsonb", "tags=$3", "salience=$4",
                "last_seen_at=$5", "forgotten_at=$6"]
        args: list[Any] = [m.id, json.dumps(m.body), m.tags, m.salience,
                           ts(m.last_seen_at), ts(m.forgotten_at)]
        if self._has_vector:
            sets.append(f"embedding=${len(args) + 1}::vector")
            args.append(self._vec(m.embedding))
        sql = f"update memory set {', '.join(sets)} where id=$1"
        async with self._pool.acquire() as c:
            await c.execute(sql, *args)

    async def touch(self, mid, t):
        from datetime import datetime, timezone
        async with self._pool.acquire() as c:
            await c.execute("update memory set last_seen_at=$2 where id=$1",
                            mid, datetime.fromtimestamp(t, tz=timezone.utc))

    async def query(self, subject, kind=None, tags=None, include_forgotten=False, limit=200):
        clauses = ["subject = $1"]
        args: list[Any] = [subject]
        if not include_forgotten:
            clauses.append("forgotten_at is null")
        if kind is not None:
            args.append(kind); clauses.append(f"kind = ${len(args)}")
        if tags:
            args.append(tags); clauses.append(f"tags @> ${len(args)}")
        args.append(limit)
        sql = (f"select * from memory where {' and '.join(clauses)} "
               f"order by last_seen_at desc limit ${len(args)}")
        async with self._pool.acquire() as c:
            rows = await c.fetch(sql, *args)
        return [self._row(r) for r in rows]

    async def visible(self, scopes, kind=None, tags=None, limit=500):
        readable = list(set(scopes) | {"*"})          # "*"-audience = public
        granted_ids = list(await self.grants_for(scopes))
        clauses = ["forgotten_at is null",
                   "(subject = any($1) or audience && $2 or id = any($3))"]
        args: list[Any] = [list(scopes), readable, granted_ids]
        if kind is not None:
            args.append(kind); clauses.append(f"kind = ${len(args)}")
        if tags:
            args.append(tags); clauses.append(f"tags @> ${len(args)}")
        args.append(limit)
        sql = (f"select * from memory where {' and '.join(clauses)} "
               f"order by salience desc, last_seen_at desc limit ${len(args)}")
        async with self._pool.acquire() as c:
            rows = await c.fetch(sql, *args)
        return [self._row(r) for r in rows]

    async def search(self, scopes, embedding, *, kind=None, tags=None, limit=300):
        # vector nearest-neighbour over the SAME visibility set as visible(): the
        # ivfflat/hnsw index on `embedding` does candidate selection in SQL so we
        # never pull the whole scope back to Python. Degrades to no-op without pgvector.
        if not self._has_vector or not embedding:
            return []
        readable = list(set(scopes) | {"*"})
        granted_ids = list(await self.grants_for(scopes))
        clauses = ["forgotten_at is null", "embedding is not null",
                   "(subject = any($1) or audience && $2 or id = any($3))"]
        args: list[Any] = [list(scopes), readable, granted_ids]
        if kind is not None:
            args.append(kind); clauses.append(f"kind = ${len(args)}")
        if tags:
            args.append(tags); clauses.append(f"tags @> ${len(args)}")
        args.append(self._vec(embedding)); qpos = len(args)
        args.append(limit)
        sql = (f"select * from memory where {' and '.join(clauses)} "
               f"order by embedding <=> ${qpos}::vector limit ${len(args)}")
        async with self._pool.acquire() as c:
            rows = await c.fetch(sql, *args)
        return [self._row(r) for r in rows]

    async def subjects(self) -> list[str]:
        async with self._pool.acquire() as c:
            rows = await c.fetch("select distinct subject from memory where forgotten_at is null")
        return [r["subject"] for r in rows]

    async def forget_expired(self, t, subjects=None):
        # ONE indexed set UPDATE: the materialised `forget_due_at` column (a STORED
        # generated column, always consistent) lets the partial index pick exactly
        # the rows past the floor — no per-row scoring, sublinear in total memories.
        from datetime import datetime, timezone
        tt = datetime.fromtimestamp(t, tz=timezone.utc)
        clauses = ["forgotten_at is null", "forget_due_at < $1"]
        args: list[Any] = [tt]
        if subjects is not None:
            args.append(list(subjects)); clauses.append(f"subject = any(${len(args)})")
        sql = f"update memory set forgotten_at = $1 where {' and '.join(clauses)}"
        async with self._pool.acquire() as c:
            res = await c.execute(sql, *args)
        return int(res.split()[-1]) if res else 0   # asyncpg returns 'UPDATE <n>'

    async def add_member(self, space, subject, role="writer"):
        async with self._pool.acquire() as c:
            await c.execute(
                """insert into space_member (space, subject, role) values ($1,$2,$3)
                   on conflict (space, subject) do update set role = excluded.role""",
                space, subject, role,
            )

    async def role_of(self, space, subject):
        async with self._pool.acquire() as c:
            r = await c.fetchrow(
                "select role from space_member where space=$1 and subject=$2", space, subject)
        return r["role"] if r else None

    async def members(self, space):
        async with self._pool.acquire() as c:
            rows = await c.fetch(
                "select subject, role from space_member where space=$1 order by subject", space)
        return [dict(r) for r in rows]

    async def remove_member(self, space, subject):
        async with self._pool.acquire() as c:
            await c.execute(
                "delete from space_member where space=$1 and subject=$2", space, subject)

    async def grant(self, memory_id, grantee, fields=None):
        async with self._pool.acquire() as c:
            await c.execute(
                """insert into memory_grant (memory_id, grantee, fields) values ($1,$2,$3)
                   on conflict (memory_id, grantee)
                   do update set fields = excluded.fields, granted_at = now(), revoked_at = null""",
                memory_id, grantee, fields,
            )

    async def revoke(self, memory_id, grantee):
        async with self._pool.acquire() as c:
            await c.execute(
                "update memory_grant set revoked_at = now() where memory_id=$1 and grantee=$2",
                memory_id, grantee)

    async def grants_for(self, scopes):
        readable = list(set(scopes) | {"*"})
        async with self._pool.acquire() as c:
            rows = await c.fetch(
                """select memory_id, fields from memory_grant
                   where revoked_at is null and grantee = any($1)""", readable)
        out: dict[int, Optional[list[str]]] = {}
        for r in rows:
            mid, f = r["memory_id"], (list(r["fields"]) if r["fields"] is not None else None)
            if mid not in out:
                out[mid] = f
            elif out[mid] is not None:
                out[mid] = None if f is None else sorted(set(out[mid]) | set(f))
        return out

    async def put_capability(self, cap: dict) -> None:
        import json
        async with self._pool.acquire() as c:
            await c.execute(
                """insert into capability (name,kind,endpoint,manifest,key_hash,status)
                   values ($1,$2,$3,$4::jsonb,$5,$6)
                   on conflict (name) do update set
                     kind=excluded.kind, endpoint=excluded.endpoint,
                     manifest=excluded.manifest, status=excluded.status,
                     last_seen_at=now()""",
                cap["name"], cap.get("kind", "http"), cap.get("endpoint"),
                json.dumps(cap.get("manifest", {})), cap.get("key_hash"),
                cap.get("status", "active"),
            )

    async def get_capability(self, name: str) -> Optional[dict]:
        import json
        async with self._pool.acquire() as c:
            r = await c.fetchrow("select * from capability where name=$1", name)
        if not r:
            return None
        d = dict(r)
        if isinstance(d.get("manifest"), str):
            d["manifest"] = json.loads(d["manifest"])
        return d

    async def list_capabilities(self) -> list[dict]:
        import json
        async with self._pool.acquire() as c:
            rows = await c.fetch("select * from capability order by name")
        out = []
        for r in rows:
            d = dict(r)
            if isinstance(d.get("manifest"), str):
                d["manifest"] = json.loads(d["manifest"])
            out.append(d)
        return out
