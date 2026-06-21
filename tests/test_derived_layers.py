"""
P2-2 DERIVED THICK-INTELLIGENCE — a knowledge graph that is a PURE FOLD of memory.

User story: as Vincent's brain accumulates facts ("Vincent works at NeuroAGI",
"Vincent manages 李小雷"), a derived layer maintains a knowledge graph ABOVE
recall — entities and weighted relations. It is never a second source of truth:

  RECOMPUTABLE  — the heartbeat keeps the graph incrementally, but it always
                  equals a from-scratch rebuild over the CURRENT memories. New
                  facts fold in; forgotten facts' edges fold out; an edge's
                  weight is just how many live memories still evidence it, so
                  decay reaches the graph for free (through recall's floor).
  NON-POLLUTING — the layer only READS. A broken extractor on one memory is
                  isolated (counted, skipped) and writes nothing back; the memory
                  stream is byte-identical whether or not the layer ran. If it
                  crashed and were deleted, not one memory would change.

Proves the P2-2 acceptance: "知识图谱可由记忆流重算一致" — graph == rebuild() at
every stage, across adds, decay, explicit forget, and an extractor that throws.
"""
import asyncio

from brain import Brain, InMemoryStore
from cortex import WorldModel, relations_from_body
from _util import NOW, DAY, at


async def fact(brain, relations, *, text="", t=NOW, salience=0.7, poison=False):
    body = {"text": text, "relations": relations}
    if poison:
        body["poison"] = True
    m = await brain.remember(body, kind="fact", salience=salience, source="test",
                             tags=["kg"], happened_at=t)
    m.created_at = m.last_seen_at = t
    await brain.store.update(m)
    return m


async def run() -> None:
    store = InMemoryStore()
    brain = Brain(store, subject="vincent")
    clock = {"t": NOW}
    clk = lambda: clock["t"]

    # an extractor that BLOWS UP on a poison memory — to prove isolation. Good
    # memories extract normally via the shipped default.
    def extract(m):
        if (m.body or {}).get("poison"):
            raise ValueError("extractor crashed on this memory")
        return relations_from_body(m)

    world = WorldModel(brain, extract=extract, clock=clk)
    world.install()

    works1 = await fact(brain, [["Vincent", "works_at", "NeuroAGI"]], t=NOW)
    await fact(brain, [{"s": "Vincent", "p": "manages", "o": "李小雷"}], t=NOW)  # dict form
    await fact(brain, [("李小雷", "works_at", "NeuroAGI")], t=NOW)               # tuple form
    works2 = await fact(brain, [["Vincent", "works_at", "NeuroAGI"]], t=NOW)    # 2nd evidence
    await fact(brain, [["Vincent", "drinks", "咖啡"]], t=NOW, salience=0.5)
    poison = await fact(brain, [["x", "y", "z"]], t=NOW, poison=True)           # will throw

    # -- stage A: fold the stream, incremental == rebuild -------------------- #
    await brain.tick(t=clk())
    g = world.graph
    assert g.nodes == {"Vincent", "NeuroAGI", "李小雷", "咖啡"}, g.nodes
    assert g.weight("Vincent", "works_at", "NeuroAGI") == 2, "recurrence strengthens the edge"
    assert g.neighbors("Vincent") == [
        ("drinks", "咖啡", 1), ("manages", "李小雷", 1), ("works_at", "NeuroAGI", 2)]
    assert g == await world.rebuild(), "incremental graph must equal a from-scratch rebuild"

    # isolation: the poison memory threw once, was skipped, and the kernel is clean
    assert world.errors == 1, "a crashing extractor is counted, not raised"
    assert (await store.get(poison.id)).body.get("poison") is True, "poison memory untouched"
    assert await brain.recall(kind="error", reinforce_on_recall=False, t=clk()) == [], \
        "the derived layer writes NOTHING back into the kernel — not even an error row"

    # -- stage B: decay retracts an edge; graph stays == rebuild ------------- #
    # 100 days pass. Everything still cared about is re-seen (last_seen pinned
    # forward); the 咖啡 fact is never reinforced, so it fades below the recall
    # floor and its edge must drop out of the graph on the next pass.
    t2 = NOW + 100 * DAY
    clock["t"] = t2
    for m in await brain.recall(kind="fact", limit=100, reinforce_on_recall=False, t=NOW):
        if "drinks" not in str(m.body):
            await at(store, m, t2)                  # re-seen -> stays alive
    await brain.tick(t=clk())
    g = world.graph
    assert "咖啡" not in g.nodes, "an un-reinforced fact decays out of the graph"
    assert g.neighbors("Vincent") == [
        ("manages", "李小雷", 1), ("works_at", "NeuroAGI", 2)]
    assert g == await world.rebuild(), "after decay, incremental must still equal rebuild"
    assert world.errors == 1, "poison still live -> not re-folded, no new error"

    # -- stage C: explicit forget weakens an edge without deleting it -------- #
    await brain.forget(works2.id)                   # one of two works_at evidences gone
    await brain.tick(t=clk())
    g = world.graph
    assert g.weight("Vincent", "works_at", "NeuroAGI") == 1, "edge weakens as evidence is forgotten"
    assert ("Vincent", "works_at", "NeuroAGI", 1) in g.edges, "but survives while one witness lives"
    assert g == await world.rebuild()

    # the surviving evidence really is works1 (sanity on which witness remains)
    assert (await store.get(works1.id)).forgotten_at is None

    print("P2-2 OK — knowledge graph folded purely from the memory stream: "
          "incremental == rebuild across add / decay / forget, edge weight tracks "
          "live evidence, a crashing extractor is isolated and pollutes nothing")


if __name__ == "__main__":
    asyncio.run(run())
