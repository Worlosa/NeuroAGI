"""
graph.py — the "thick intelligence" derived layer: a knowledge graph that is a
PURE FOLD over the memory stream.

README's promise is a wiki the brain maintains incrementally above recall — never
inside the kernel. This is the smallest honest version of that: relations carried
by memories (a perceiver, an LLM extractor, or a plain fact writes
`body["relations"] = [[subject, predicate, object], ...]`) are folded into a
directed graph of entities and weighted edges. Two invariants make it a real
DERIVED layer, not a second source of truth:

  RECOMPUTABLE  — the graph is a deterministic function of the CURRENT memories.
                  `rebuild()` folds everything from scratch; the heartbeat
                  `step()` folds only the delta (new memories in, forgotten
                  memories' edges out). The two always agree:
                  `world.graph == await world.rebuild()`. So when a memory decays
                  and is forgotten, the edges it alone supported disappear on the
                  next pass — the graph "uses it or loses it" exactly like recall.
  NON-POLLUTING — this layer only READS (via recall) and holds its projection in
                  memory; it writes NOTHING back into the kernel. A broken
                  extractor on one memory is isolated (counted, skipped) and can
                  never corrupt the memory stream. If the whole layer crashed and
                  were deleted, not one memory would change.

Edge weight is the number of live memories that evidence the triple, so an edge
strengthens as the same relation recurs and weakens as its evidence is forgotten
— decay reaches the graph for free, through recall.

Zero dependencies; entities are exact strings (optionally run through a pure
`normalize` for aliasing/casefolding) so recompute is bit-for-bit deterministic.
"""
from __future__ import annotations

from typing import Awaitable, Callable, Iterable, Optional

from brain.store import now

# An extractor turns one memory into relation triples: (subject, predicate, object).
# Raising = "couldn't read this one" -> the memory is skipped, never the kernel.
Triple = tuple[str, str, str]
Extractor = Callable[[object], Iterable[Triple]]
Normalize = Callable[[str], str]


def relations_from_body(m) -> list[Triple]:
    """Default extractor: read explicit triples a memory carries in body['relations'].

    Each item may be [s, p, o] / (s, p, o) or {"s","p","o"} (also subject/predicate/
    object, or from/rel/to). Anything else is ignored. This is the seam a real LLM
    relation-extractor plugs into — it writes triples onto memories; we just fold.
    """
    rels = (getattr(m, "body", None) or {}).get("relations") or []
    out: list[Triple] = []
    for r in rels:
        if isinstance(r, dict):
            s = r.get("s") or r.get("subject") or r.get("from")
            p = r.get("p") or r.get("predicate") or r.get("rel")
            o = r.get("o") or r.get("object") or r.get("to")
        elif isinstance(r, (list, tuple)) and len(r) == 3:
            s, p, o = r
        else:
            continue
        if s and p and o:
            out.append((str(s), str(p), str(o)))
    return out


class Graph:
    """A directed multigraph of entities; each edge keeps its evidence memory ids.

    Pure data structure — no I/O. Weight of an edge = how many live memories
    evidence it. Equality is by deterministic snapshot, so two foldings of the
    same memory set compare equal regardless of insertion order.
    """

    def __init__(self) -> None:
        self._edges: dict[Triple, set[int]] = {}     # (s,p,o) -> evidence memory ids
        self._by_mid: dict[int, set[Triple]] = {}    # memory id -> triples it evidences

    def add_triple(self, s: str, p: str, o: str, mid: int) -> None:
        key = (s, p, o)
        self._edges.setdefault(key, set()).add(mid)
        self._by_mid.setdefault(mid, set()).add(key)

    def remove_evidence(self, mid: int) -> None:
        """Drop one memory's contribution; an edge with no evidence left vanishes."""
        for key in self._by_mid.pop(mid, ()):
            ev = self._edges.get(key)
            if ev is None:
                continue
            ev.discard(mid)
            if not ev:
                del self._edges[key]

    @property
    def nodes(self) -> set[str]:
        ns: set[str] = set()
        for (s, _p, o) in self._edges:
            ns.add(s)
            ns.add(o)
        return ns

    @property
    def edges(self) -> list[tuple[str, str, str, int]]:
        return [(s, p, o, len(ev)) for (s, p, o), ev in self._edges.items()]

    def weight(self, s: str, p: str, o: str) -> int:
        return len(self._edges.get((s, p, o), ()))

    def neighbors(self, entity: str) -> list[tuple[str, str, int]]:
        """Outgoing edges of `entity` as (predicate, object, weight), sorted."""
        return sorted((p, o, len(ev)) for (s, p, o), ev in self._edges.items()
                      if s == entity)

    def snapshot(self) -> dict:
        """A deterministic, order-independent view — the canonical identity of the graph."""
        return {
            "nodes": sorted(self.nodes),
            "edges": sorted((s, p, o, len(ev)) for (s, p, o), ev in self._edges.items()),
        }

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Graph) and self.snapshot() == other.snapshot()

    def __repr__(self) -> str:
        return f"Graph(nodes={len(self.nodes)}, edges={len(self._edges)})"


class WorldModel:
    """Maintain a knowledge Graph as a derived projection of one subject's memories.

    install() mounts step() as a heartbeat watcher: each tick folds the DELTA
    (memories newly visible since last pass in, forgotten memories' edges out),
    keeping `self.graph` byte-identical to a from-scratch rebuild() at all times.
    """

    def __init__(self, brain, *, extract: Optional[Extractor] = None,
                 normalize: Optional[Normalize] = None,
                 clock: Optional[Callable[[], float]] = None,
                 kind: Optional[str] = None, scan_limit: int = 1000) -> None:
        self.brain = brain
        self.extract = extract or relations_from_body
        self.normalize = normalize or (lambda e: e)
        self.clock = clock
        self.kind = kind                 # None = fold every kind; or restrict (e.g. "fact")
        self.scan_limit = scan_limit
        self.graph = Graph()
        self._seen: set[int] = set()     # memory ids currently folded into self.graph
        self.errors = 0                  # extractor failures isolated (never raised)

    def install(self):
        @self.brain.watch
        async def world_model(b) -> None:
            await self.step(b)
        return world_model

    async def _rows(self, b):
        t = self.clock() if self.clock is not None else now()
        return await b.recall(kind=self.kind, limit=self.scan_limit,
                              reinforce_on_recall=False, t=t)

    def _fold_into(self, g: Graph, m, *, track: bool = True) -> None:
        try:
            triples = list(self.extract(m))
        except Exception:                # one bad memory must not stop the fold...
            if track:
                self.errors += 1
            return                       # ...and never touches the kernel
        for (s, p, o) in triples:
            g.add_triple(self.normalize(s), p, self.normalize(o), m.id)

    async def step(self, b=None) -> None:
        """Incrementally reconcile the graph with the live memory set."""
        b = b or self.brain
        rows = await self._rows(b)
        live = {m.id: m for m in rows}
        for mid in self._seen - live.keys():     # forgotten -> retract its edges
            self.graph.remove_evidence(mid)
        for mid in live.keys() - self._seen:     # newly visible -> fold it in
            self._fold_into(self.graph, live[mid])
        self._seen = set(live.keys())

    async def rebuild(self, b=None) -> Graph:
        """Recompute the whole graph from scratch over the current memories (pure)."""
        b = b or self.brain
        g = Graph()
        for m in await self._rows(b):
            self._fold_into(g, m, track=False)
        return g
