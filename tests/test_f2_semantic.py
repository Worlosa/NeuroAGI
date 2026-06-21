"""
F2 — semantic recall: link paraphrased mentions that lexical match misses.

User story: ASR notes phrase the same itch differently across days ("想换工作
了" / "换工作的念头又来了"). Lexical recall can't connect them; the semantic
layer ranks them together — while decayed/forgotten memories stay buried.

Proves: deterministic zero-dep embedder, similarity sanity, decay-aware
semantic ranking, and the pluggable embedder protocol (one method: embed).
"""
import asyncio

from brain import Brain, InMemoryStore
from cortex import HashEmbedder, SemanticIndex, cosine, semantic_recall
from _util import NOW, DAY


async def run() -> None:
    emb = HashEmbedder()

    # deterministic across calls (and runs: crc32, not salted hash())
    assert emb.embed("最近老想换个工作环境") == emb.embed("最近老想换个工作环境")

    close = cosine(emb.embed("想换工作了"), emb.embed("换工作的念头又来了"))
    far = cosine(emb.embed("想换工作了"), emb.embed("今晚吃了一碗牛肉面"))
    assert close > far and close >= 0.2 and far < 0.15, (close, far)

    store = InMemoryStore()
    brain = Brain(store, subject="vincent")

    async def note(text, *, salience=0.6, last_seen=NOW):
        m = await brain.remember({"text": text}, kind="observation", salience=salience)
        m.happened_at = m.created_at = m.last_seen_at = last_seen
        await store.update(m)
        return m

    await note("这版需求又被推翻了，真想换工作")
    await note("换工作的念头又来了")
    await note("今晚吃了一碗牛肉面")
    # decayed long ago -> must NOT resurface, however similar
    await note("想换工作，受够了", salience=0.3, last_seen=NOW - 60 * DAY)

    hits = await semantic_recall(brain, "想换工作", t=NOW, min_sim=0.15)
    texts = [m.body["text"] for m, _ in hits]
    assert texts and all("换工作" in s for s in texts), texts
    assert all("牛肉面" not in s for s in texts)
    assert all("受够了" not in s for s in texts), "forgotten memories must stay buried"
    sims = [s for _, s in hits]
    assert sims == sorted(sims, reverse=True)

    # pluggable protocol: anything with .embed(text) -> list[float] works
    class TwoAxisEmbedder:
        def embed(self, text):
            return [1.0, 0.0] if "工作" in text else [0.0, 1.0]

    idx = SemanticIndex(TwoAxisEmbedder())
    hits = await semantic_recall(brain, "工作", t=NOW, index=idx, min_sim=0.5)
    assert all("工作" in m.body["text"] for m, _ in hits)

    print("F2 OK — paraphrases linked, noise apart, decay respected, embedder pluggable")


if __name__ == "__main__":
    asyncio.run(run())
