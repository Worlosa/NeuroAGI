"""
F3 — need hypotheses: weak signals accumulate into a confirmed user need.

User story A (rule): Vincent opted into emotion tracking. Three negative
moments across days are not three isolated notes — they are EVIDENCE for one
hypothesis ("情绪持续低落"), whose confidence grows with each hit (and never
double-counts an old one). At the threshold it is PROMOTED: the mined need
becomes a focus dimension, steering future triage.

User story B (cluster + dismissal): repeated paraphrased mentions of changing
jobs auto-cluster into a candidate WITHOUT any rule; the user says "想多了"
and the dismissed guess never resurrects from the same signals.

Proves: the generalisation of the reflection streak — gradual need-modelling
from noise, with user feedback closing the loop.
"""
import asyncio

from brain import Brain, InMemoryStore
from cortex import HypothesisEngine
from _util import NOW, DAY


async def note(brain, text, *, tags=None, t=NOW):
    m = await brain.remember({"text": text}, kind="observation",
                             salience=0.6, tags=tags or [])
    m.happened_at = m.created_at = m.last_seen_at = t
    await brain.store.update(m)
    return m


async def story_a_rule_streak() -> None:
    brain = Brain(InMemoryStore(), subject="vincent")
    clock = {"t": NOW}
    clk = lambda: clock["t"]
    # gain .35 / promote .7: exactly three pieces of evidence promote (the
    # same arithmetic as install_reflection's streak=3 — generalised).
    engine = HypothesisEngine(brain, clock=clk, gain=0.35, promote_at=0.7,
                              auto_cluster=False)
    engine.rule("emotion:negative", "情绪持续低落，需要关怀", dimension="情绪")
    engine.install()

    await note(brain, "今天很烦", tags=["emotion:negative"], t=NOW)
    clock["t"] = NOW + 1
    await brain.tick(t=clk())
    hyps = await brain.recall(kind="hypothesis", reinforce_on_recall=False, t=clk())
    assert len(hyps) == 1 and hyps[0].body["status"] == "candidate"
    assert hyps[0].body["confidence"] == 0.35 and len(hyps[0].body["evidence"]) == 1

    # an empty tick must not re-count old evidence
    clock["t"] = NOW + 2
    await brain.tick(t=clk())
    hyps = await brain.recall(kind="hypothesis", reinforce_on_recall=False, t=clk())
    assert hyps[0].body["confidence"] == 0.35, "evidence must never double-count"

    await note(brain, "又加班，心累", tags=["emotion:negative"], t=NOW + DAY)
    clock["t"] = NOW + DAY + 1
    await brain.tick(t=clk())
    await note(brain, "睡不着", tags=["emotion:negative"], t=NOW + 2 * DAY)
    clock["t"] = NOW + 2 * DAY + 1
    await brain.tick(t=clk())

    hyps = await brain.recall(kind="hypothesis", reinforce_on_recall=False, t=clk())
    assert hyps[0].body["status"] == "promoted"
    assert hyps[0].body["confidence"] >= 0.7 and len(hyps[0].body["evidence"]) == 3
    foci = await brain.recall(kind="focus", reinforce_on_recall=False, t=clk())
    assert foci and foci[0].body["text"] == "情绪", "promotion must mint a focus"
    assert "dim:情绪" in foci[0].tags


async def story_b_cluster_and_dismiss() -> None:
    brain = Brain(InMemoryStore(), subject="vincent")
    clock = {"t": NOW}
    clk = lambda: clock["t"]
    promoted = []

    async def record_only(b, hyp):                       # host decides what promotion does
        promoted.append(hyp.id)

    engine = HypothesisEngine(brain, clock=clk, gain=0.35, promote_at=0.9,
                              cluster_k=3, cluster_sim=0.3, on_promote=record_only)
    engine.install()

    # two paraphrased mentions: not yet a pattern
    await note(brain, "提到想换工作（这版需求被推翻，很烦）", t=NOW)
    await note(brain, "提到想换工作（刷到一个心动的JD）", t=NOW + DAY)
    clock["t"] = NOW + DAY + 1
    await brain.tick(t=clk())
    hyps = await brain.recall(kind="hypothesis", reinforce_on_recall=False, t=clk())
    assert hyps == [], "two mentions must not yet form a hypothesis (k=3)"

    # the third mention crosses the repetition bar -> candidate appears
    await note(brain, "提到想换工作（和老张吃饭又聊到）", t=NOW + 2 * DAY)
    clock["t"] = NOW + 2 * DAY + 1
    await brain.tick(t=clk())
    hyps = await brain.recall(kind="hypothesis", reinforce_on_recall=False, t=clk())
    assert len(hyps) == 1 and hyps[0].body["status"] == "candidate"
    assert len(hyps[0].body["evidence"]) == 3 and "换工作" in hyps[0].body["text"]
    assert promoted == [], "0.725 < promote_at=0.9: not promoted yet"

    # another tick: same signals must not spawn a duplicate cluster
    clock["t"] = NOW + 2 * DAY + 2
    await brain.tick(t=clk())
    hyps = await brain.recall(kind="hypothesis", reinforce_on_recall=False, t=clk())
    assert len(hyps) == 1

    # proposing an equivalent guess dedups onto the existing candidate
    same = await engine.propose("提到想换工作（其实就是想换）", t=clk())
    assert same.id == hyps[0].id

    # the user says "想多了" -> dismissed; old evidence never resurrects it
    await engine.resolve(hyps[0].id, accept=False, t=clk())
    await note(brain, "提到想换工作（朋友圈又看到内推）", t=NOW + 3 * DAY)
    clock["t"] = NOW + 3 * DAY + 1
    await brain.tick(t=clk())
    hyps = await brain.recall(kind="hypothesis", reinforce_on_recall=False, t=clk())
    assert len(hyps) == 1 and hyps[0].body["status"] == "dismissed"
    assert promoted == [], "a dismissed hypothesis must stay dismissed"


async def run() -> None:
    await story_a_rule_streak()
    await story_b_cluster_and_dismiss()
    print("F3 OK — streak generalised to rules, clusters mine needs from repetition, "
          "promotion mints focus, dismissal sticks")


if __name__ == "__main__":
    asyncio.run(run())
