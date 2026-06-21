"""
P1-1 RECALL SCALE — semantic recall + decay ranking, candidate selection in the store.

Lexical recall (`query not in body`) can't link "换工作" to "跳槽" — different
characters, same meaning. And at a million memories you cannot pull every visible
row back into Python to score it. P1-1 fixes both with one move: an injected
embedder turns text into a vector at remember-time, and the STORE does vector
nearest-neighbour to hand back a small candidate set (an ANN index in Postgres,
brute force here). recall() then ranks that set by similarity x aliveness, so
decay still governs and forgotten/faded memories never resurface.

This test injects a deterministic CONCEPT embedder — a stand-in for a real
embedding model (the production swap is one .embed method) — so the assertions
are exact:

  * a memory phrased "跳槽" is recalled by the synonym query "换工作"
    (the lexical path returns nothing for the same query)
  * an unrelated concept ("晚饭") is NOT pulled in
  * a decayed memory below FLOOR does not resurface even though it matches
  * store.search is the bounded candidate stage: returns <= limit, similarity-ordered,
    scope-isolated (bob cannot semantically reach alice's private notes)
"""
import asyncio
import math

from brain import Brain, InMemoryStore
from _util import NOW, DAY, at, texts


# A tiny stand-in for a real embedding model: every text maps onto the concept
# axes whose vocabulary it mentions. Synonyms ("跳槽"/"换工作") share an axis, so
# their vectors are identical; unrelated concepts are orthogonal. This is exactly
# the .embed(text)->vector seam a production model plugs into.
CONCEPTS = {
    "job":    ["跳槽", "换工作", "新公司", "离职", "面试", "工作"],
    "food":   ["晚饭", "吃饭", "餐厅", "外卖", "吃啥"],
    "health": ["过敏", "青霉素", "医生", "体检"],
    "travel": ["机票", "酒店", "旅行", "出差"],
}


class ConceptEmbedder:
    def embed(self, text: str) -> list[float]:
        text = text or ""
        v = [0.0] * len(CONCEPTS)
        for i, words in enumerate(CONCEPTS.values()):
            if any(w in text for w in words):
                v[i] = 1.0
        n = math.sqrt(sum(x * x for x in v))
        return [x / n for x in v] if n else v


async def run() -> None:
    store = InMemoryStore()
    emb = ConceptEmbedder()
    alice = Brain(store, subject="alice", embedder=emb)
    bob = Brain(store, subject="bob", embedder=emb)

    # day 0: a realistic mix, plus noise to make the candidate stage matter
    job_hi = await alice.remember({"text": "我想跳槽去新公司"}, salience=0.8, happened_at=NOW)
    job_lo = await alice.remember({"text": "面试准备清单"}, salience=0.6, happened_at=NOW)
    food   = await alice.remember({"text": "晚饭吃啥好呢"}, salience=0.9, happened_at=NOW)
    stale  = await alice.remember({"text": "去年的离职念头"}, salience=0.3, happened_at=NOW)
    for m in (job_hi, job_lo, food):
        await at(store, m, NOW)
    await at(store, stale, NOW - 120 * DAY)      # decayed far below FLOOR by t=NOW
    for i in range(20):                          # noise: unrelated concepts
        n = await alice.remember({"text": f"出差订机票 {i}"}, salience=0.7, happened_at=NOW)
        await at(store, n, NOW)

    # --- the lexical path CANNOT bridge the synonym -------------------------
    lexical = Brain(store, subject="alice")      # no embedder => substring match
    assert texts(await lexical.recall(query="换工作", t=NOW, reinforce_on_recall=False)) == [], \
        "lexical recall must miss 跳槽 for the query 换工作 (different characters)"

    # --- the semantic path bridges it, and decay still governs -------------
    hits = await alice.recall(query="换工作", t=NOW, reinforce_on_recall=False)
    h = texts(hits)
    assert "我想跳槽去新公司" in h, "synonym query must recall the 跳槽 memory"
    assert "面试准备清单" in h, "same concept, lower salience, still recalled"
    assert "晚饭吃啥好呢" not in h, "an orthogonal concept must not be pulled in"
    assert "出差订机票 0" not in h, "travel noise is orthogonal to a job query"
    assert "去年的离职念头" not in h, "a decayed memory must not resurface, even on-concept"

    # similarity x aliveness: same concept, the fresher/higher-salience wins
    assert hits[0].body["text"] == "我想跳槽去新公司"

    # --- store.search is the bounded, scope-isolated candidate stage -------
    qv = emb.embed("换工作")
    cands = await store.search(["alice"], qv, limit=2)
    assert len(cands) <= 2, "the ANN stage hands back at most `limit` candidates"
    # the decayed memory is still a CANDIDATE (search is pre-decay) — proving the
    # two-stage split: the store selects by vector, recall filters by aliveness.
    all_cands = texts(await store.search(["alice"], qv, limit=1000))
    assert "去年的离职念头" in all_cands, "search is pre-decay: a faded memory is still a candidate"
    # similarity ordering: on-concept (job) candidates rank before the orthogonal food one
    assert all_cands.index("我想跳槽去新公司") < all_cands.index("晚饭吃啥好呢")

    # bob cannot semantically reach alice's private memories
    assert await store.search(["bob"], qv, limit=10) == []
    assert texts(await bob.recall(query="换工作", t=NOW, reinforce_on_recall=False)) == []

    print("RECALL-SCALE OK — semantic recall bridges synonyms the lexical path misses, "
          "store-side ANN bounds candidates, decay still governs, scopes isolated")


if __name__ == "__main__":
    asyncio.run(run())
