"""
semantic.py — fuzzy recall over noisy input, zero dependencies.

ASR text is noisy (homophones, typos), and the same need surfaces in
different words. Lexical recall (substring match) cannot link "想换工作" to
"换工作的念头又来了". This module adds the semantic layer everything noisy
depends on — dedup in triage, evidence linking in hypothesis.py:

  HashEmbedder    deterministic char n-gram hashing -> a unit vector. It
                  catches paraphrase/typo SURFACE overlap with zero deps and
                  zero network. It is NOT a neural embedding: it will not link
                  "跳槽" to "换工作". For true synonymy, swap in any object
                  with .embed(text) -> list[float] (an embedding API client);
                  every consumer relies only on that one-method protocol.
  SemanticIndex   caches memory vectors (a vector is a pure function of the
                  memory's text — recomputable, never authoritative).
  semantic_recall query -> [(memory, similarity)], decay-aware: candidates
                  come from normal recall, so forgotten/decayed memories can
                  never resurface; similarity only reranks the living.
"""
from __future__ import annotations

import math
import zlib
from typing import Optional


def _ngrams(text: str, ns=(2, 3)):
    s = "".join(text.lower().split())
    for n in ns:
        for i in range(len(s) - n + 1):
            yield s[i:i + n]


class HashEmbedder:
    """Deterministic char n-gram hashing embedder (signed feature hashing)."""

    def __init__(self, dim: int = 256, grams=(2, 3)) -> None:
        self.dim = dim
        self.grams = grams

    def embed(self, text: str) -> list[float]:
        v = [0.0] * self.dim
        for g in _ngrams(text or "", self.grams):
            h = zlib.crc32(g.encode("utf-8"))          # crc32: stable across runs
            sign = 1.0 if (h >> 16) & 1 else -1.0
            v[h % self.dim] += sign
        norm = math.sqrt(sum(x * x for x in v))
        if norm > 0:
            v = [x / norm for x in v]
        return v


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b))           # vectors are unit-length


def memory_text(m) -> str:
    return str(m.body.get("text") or m.body)


class SemanticIndex:
    """Vector cache over memories. Pure derivation: safe to drop and rebuild."""

    def __init__(self, embedder=None) -> None:
        self.embedder = embedder or HashEmbedder()
        self._cache: dict[int, tuple[str, list[float]]] = {}

    def vector(self, m) -> list[float]:
        text = memory_text(m)
        hit = self._cache.get(m.id)
        if hit is not None and hit[0] == text:
            return hit[1]
        vec = self.embedder.embed(text)
        if m.id is not None:
            self._cache[m.id] = (text, vec)
        return vec

    def similarity(self, query, m) -> float:
        qv = query if isinstance(query, list) else self.embedder.embed(query)
        return cosine(qv, self.vector(m))


async def semantic_recall(
    brain, query: str, *, kind: Optional[str] = None,
    tags: Optional[list[str]] = None, limit: int = 10, candidates: int = 300,
    min_sim: float = 0.25, t: Optional[float] = None, index: Optional[SemanticIndex] = None,
) -> list[tuple]:
    """Rank living memories by semantic similarity to `query`.

    Returns [(memory, similarity)] sorted best-first. Candidates are fetched
    through normal recall (decay respected, no reinforcement — this is a pure
    read; reinforce explicitly if a hit gets used).
    """
    idx = index or SemanticIndex()
    rows = await brain.recall(kind=kind, tags=tags, limit=candidates,
                              reinforce_on_recall=False, t=t)
    qv = idx.embedder.embed(query)
    scored = [(idx.similarity(qv, m), m) for m in rows]
    scored = [(s, m) for s, m in scored if s >= min_sim]
    scored.sort(key=lambda x: x[0], reverse=True)
    return [(m, s) for s, m in scored[:limit]]
