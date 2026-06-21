"""
hypothesis.py — mine user NEEDS from noise, gradually.

This is the missing middle between "file one observation" (triage) and
"compress the day" (sleep): a NEED HYPOTHESIS is a kind="hypothesis" memory
that starts as a weak guess, ACCUMULATES EVIDENCE (memory ids) as similar
signals recur, and is PROMOTED once confidence crosses a threshold — by
default it becomes a focus dimension (so triage starts paying attention), and
the host may additionally confirm with the user through the policy gate.

Where candidates come from (all additive, none touches the kernel):

  rules         a stable tag recurring (e.g. emotion:negative) — this is the
                GENERALISATION of consolidate.install_reflection's streak:
                3 hits with the default gain cross the default threshold.
  auto-cluster  K mutually-similar recent memories not yet explained by any
                hypothesis: repetition IS the signal, semantic match links
                paraphrases ("想换工作" / "换工作的念头又来了").
  propose()     anything smarter — e.g. an LLM inducing needs from the day's
                raws at sleep time (integrations/pyagent/induction.py) — feeds
                candidates through the same call.

Confidence: c' = 1 - (1-c)(1-gain) per NEW evidence (diminishing returns).
Evidence ids are recorded on the hypothesis, so nothing is double-counted
across ticks and a dismissed hypothesis never resurrects from old signals.

Because hypotheses are ordinary memories, a candidate that stops gathering
evidence DECAYS AND IS FORGOTTEN like everything else — wrong guesses clean
themselves up. Evidence keeps `last_seen_at` fresh, so a live thread stays
alive. (= "use it or lose it", applied to the brain's own guesses.)
"""
from __future__ import annotations

from typing import Awaitable, Callable, Optional

from brain.store import now

from .semantic import SemanticIndex

RAW_KINDS = ("observation", "fact")

# on_promote(brain, hypothesis_memory) -> None; replaces the default promotion.
PromoteHook = Callable[[object, object], Awaitable[None]]


class HypothesisEngine:
    def __init__(
        self, brain, *, index: Optional[SemanticIndex] = None,
        clock: Optional[object] = None,
        gain: float = 0.35, promote_at: float = 0.7,
        match_sim: float = 0.40, cluster_k: int = 3, cluster_sim: float = 0.35,
        auto_cluster: bool = True, scan_limit: int = 300,
        on_promote: Optional[PromoteHook] = None,
    ) -> None:
        self.brain = brain
        self.index = index or SemanticIndex()
        self.clock = clock
        self.gain = gain
        self.promote_at = promote_at
        self.match_sim = match_sim
        self.cluster_k = cluster_k
        self.cluster_sim = cluster_sim
        self.auto_cluster = auto_cluster
        self.scan_limit = scan_limit
        self.on_promote = on_promote
        self._rules: list[dict] = []

    # -- declarative evidence rules (the streak, generalised) ---------------- #
    def rule(self, tag: str, text: str, *, dimension: Optional[str] = None) -> None:
        """Every memory carrying `tag` is evidence for the hypothesis `text`."""
        self._rules.append({"tag": tag, "text": text, "dimension": dimension})

    # -- lifecycle ------------------------------------------------------------ #
    def install(self):
        @self.brain.watch
        async def hypothesize(b) -> None:
            await self.step(b)
        return hypothesize

    async def step(self, b=None) -> None:
        """One pass: attach fresh evidence, cluster the unexplained, promote."""
        b = b or self.brain
        t = self.clock() if self.clock is not None else now()
        rows = await b.recall(limit=self.scan_limit, reinforce_on_recall=False, t=t)
        hyps = [m for m in rows if m.kind == "hypothesis"]
        raws = [m for m in rows if m.kind in RAW_KINDS]
        raws.sort(key=lambda m: (m.happened_at, m.id))

        # 1) rules: tag streaks feed their (single) hypothesis
        for rule in self._rules:
            hyp = next((h for h in hyps if h.body.get("rule") == rule["tag"]), None)
            if hyp is not None and hyp.body.get("status") != "candidate":
                continue                                   # promoted/dismissed: settled
            fresh = [m for m in raws if rule["tag"] in m.tags
                     and (hyp is None or m.id not in hyp.body.get("evidence", []))]
            if not fresh:
                continue
            if hyp is None:
                hyp = await self.propose(rule["text"], dimension=rule["dimension"],
                                         rule=rule["tag"], t=t, b=b)
                hyps.append(hyp)
            for m in fresh:
                await self._attach(b, hyp, m, t)

        # 2) semantic evidence: open hypotheses absorb similar new signals.
        # "explained" (= excluded from clustering) counts only CONTENT
        # hypotheses: a rule explains a tag dimension (e.g. the mood), not the
        # topic — "烦死了，真想换工作" evidences the mood streak AND still
        # belongs in the job-change cluster.
        explained = {mid for h in hyps if not h.body.get("rule")
                     for mid in h.body.get("evidence", [])}
        for hyp in hyps:
            if hyp.body.get("status") != "candidate" or hyp.body.get("rule"):
                continue
            hv = self.index.vector(hyp)
            for m in raws:
                if m.id in hyp.body.get("evidence", []):
                    continue
                if self.index.similarity(hv, m) >= self.match_sim:
                    await self._attach(b, hyp, m, t)
                    explained.add(m.id)

        # 3) auto-cluster: repeated similar signals nobody explains yet.
        # single-linkage: join the group if similar to ANY member — the same
        # topic resurfaces with drifting phrasings, so similarity is transitive.
        if self.auto_cluster:
            pool = [m for m in raws if m.id not in explained]
            used: set[int] = set()
            for i, m in enumerate(pool):
                if m.id in used:
                    continue
                members = [m]
                grew = True
                while grew:                            # to fixpoint: a late joiner
                    grew = False                       # can pull in earlier passes
                    for o in pool[i + 1:]:
                        if o.id in used or any(o.id == x.id for x in members):
                            continue
                        if any(self.index.similarity(self.index.vector(x), o)
                               >= self.cluster_sim for x in members):
                            members.append(o)
                            grew = True
                if len(members) < self.cluster_k:
                    continue
                used.update(x.id for x in members)
                latest = max(members, key=lambda x: x.happened_at)
                hyp = await self.propose(str(latest.body.get("text") or latest.body),
                                         t=t, b=b)
                for x in members:
                    await self._attach(b, hyp, x, t)
                hyps.append(hyp)

        # 4) promote what has earned it
        for hyp in hyps:
            if (hyp.body.get("status") == "candidate"
                    and hyp.body.get("confidence", 0.0) >= self.promote_at):
                await self._promote(b, hyp, t)

    # -- primitives ------------------------------------------------------------ #
    async def propose(self, text: str, *, dimension: Optional[str] = None,
                      rule: Optional[str] = None, t: Optional[float] = None,
                      b=None):
        """Create a candidate hypothesis (deduped semantically against open ones)."""
        b = b or self.brain
        t = t if t is not None else (self.clock() if self.clock is not None else now())
        existing = await b.recall(kind="hypothesis", limit=50,
                                  reinforce_on_recall=False, t=t)
        qv = self.index.embedder.embed(text)
        for h in existing:                              # an equivalent guess exists
            if h.body.get("status") == "candidate" \
                    and self.index.similarity(qv, h) >= self.match_sim:
                return h
        tags = ["hypothesis"] + ([f"dim:{dimension}"] if dimension else [])
        m = await b.remember(
            {"text": text, "dimension": dimension, "rule": rule,
             "status": "candidate", "confidence": 0.0, "evidence": [],
             "last_evidence_at": t},
            kind="hypothesis", salience=0.8, source="hypothesis",
            tags=tags, happened_at=t,
        )
        m.created_at = m.last_seen_at = t
        await b.store.update(m)
        return m

    async def _attach(self, b, hyp, evidence_memory, t: float) -> None:
        body = hyp.body
        body.setdefault("evidence", []).append(evidence_memory.id)
        c = body.get("confidence", 0.0)
        body["confidence"] = round(1.0 - (1.0 - c) * (1.0 - self.gain), 4)
        body["last_evidence_at"] = t
        hyp.last_seen_at = t                            # evidence keeps the guess alive
        await b.store.update(hyp)

    async def _promote(self, b, hyp, t: float) -> None:
        hyp.body["status"] = "promoted"
        hyp.salience = 0.95
        hyp.last_seen_at = t
        await b.store.update(hyp)
        if self.on_promote is not None:
            await self.on_promote(b, hyp)
            return
        # default: the mined need becomes a focus dimension -> triage starts
        # steering archival toward it (same shape focus.set_focus writes).
        dim = hyp.body.get("dimension") or hyp.body.get("text")
        fm = await b.remember(
            {"text": dim, "note": hyp.body.get("text", "")},
            kind="focus", salience=0.95, source="hypothesis",
            tags=["focus", f"dim:{dim}"], happened_at=t,
        )
        fm.created_at = fm.last_seen_at = t
        await b.store.update(fm)

    async def resolve(self, hypothesis_id: int, *, accept: bool, t: Optional[float] = None):
        """User feedback on a guess: accept -> promote now; reject -> dismiss.

        A dismissed hypothesis keeps its evidence ids, so the same old signals
        can never re-cluster into the same guess; it then fades out on its own.
        """
        b = self.brain
        t = t if t is not None else (self.clock() if self.clock is not None else now())
        hyp = await b.store.get(hypothesis_id)
        if hyp is None or hyp.kind != "hypothesis":
            return None
        if accept:
            await self._promote(b, hyp, t)
        else:
            hyp.body["status"] = "dismissed"
            hyp.salience = 0.3                          # let the wrong guess fade
            await b.store.update(hyp)
        return hyp
