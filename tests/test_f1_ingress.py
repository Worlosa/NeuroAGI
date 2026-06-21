"""
F1 — multimodal ingress: ONE envelope, per-modality perceivers, deadletter.

User story: Vincent's recorder pen (asr), smart glasses (vision) and heart-rate
band (sensor:hr) all push raw signals through the SAME ingest_signal envelope.
The inbox pump perceives them in EVENT-TIME order, routes each modality to its
own perceiver, drops normal sensor readings as noise, retries a poisoned item
a bounded number of times before deadlettering it, and never wedges on it.

Proves: hardware-agnostic ingress — adding a new device type = registering one
perceiver; nothing else changes (and the kernel is untouched).
"""
import asyncio

from brain import Brain, InMemoryStore
from cortex import Ingress, ingest_signal, make_sensor_perceiver, file_memory
from _util import NOW


async def run() -> None:
    store = InMemoryStore()
    brain = Brain(store, subject="vincent")
    clock = {"t": NOW}
    clk = lambda: clock["t"]

    heard: list[str] = []

    async def asr_perceiver(b, m) -> None:
        text = m.body.get("text", "")
        if "毒丸" in text:
            raise RuntimeError("unparseable blob")
        heard.append(text)
        await file_memory(b, {"text": f"[听写] {text}"}, kind="observation",
                          tags=list(m.tags), source=m.body["device"],
                          t=m.body["at"])

    def hr_rule(body):
        hr = (body.get("data") or {}).get("hr", 0)
        if hr <= 95:
            return None                                # normal -> noise
        return {"text": f"静息心率 {hr}，偏高", "tags": ["dim:健康"], "salience": 0.6}

    ing = Ingress(brain, clock=clk, max_attempts=2)
    ing.register("asr", asr_perceiver)
    ing.register("sensor", make_sensor_perceiver(hr_rule))   # matches sensor:hr by prefix
    ing.install()

    # -- envelope + chronological pumping ----------------------------------- #
    await ingest_signal(brain, modality="asr", device="recorder", text="第二句",
                        speaker="vincent", session="s1", t=NOW + 120)
    await ingest_signal(brain, modality="asr", device="recorder", text="第一句",
                        t=NOW + 60)
    m_hr = await ingest_signal(brain, modality="sensor:hr", device="band",
                               data={"hr": 102}, t=NOW + 30)
    assert "modality:sensor:hr" in m_hr.tags and "device:band" in m_hr.tags
    await ingest_signal(brain, modality="sensor:hr", device="band",
                        data={"hr": 72}, t=NOW + 40)         # normal -> dropped
    await ingest_signal(brain, modality="vision", device="glasses",
                        text="白板照片：Q3 OKR", t=NOW + 90)  # no perceiver -> deadletter

    clock["t"] = NOW + 300
    await brain.tick(t=clk())

    assert heard == ["第一句", "第二句"], f"event-time order broken: {heard}"

    obs = await brain.recall(kind="observation", reinforce_on_recall=False, t=clk())
    obs_texts = [m.body["text"] for m in obs]
    assert any("心率 102" in s for s in obs_texts), "high HR must be filed"
    assert not any("72" in s for s in obs_texts), "normal HR must be dropped as noise"
    spoken = [m for m in obs if "speaker:vincent" in m.tags]
    assert spoken, "speaker must survive into the filed memory's tags"

    dead = await brain.recall(kind="deadletter", reinforce_on_recall=False, t=clk())
    assert len(dead) == 1 and dead[0].body["modality"] == "vision"
    assert "no perceiver" in dead[0].body["error"]

    left = await brain.recall(kind="inbox", reinforce_on_recall=False, t=clk())
    assert left == [], "every signal must be consumed or deadlettered"

    # -- poison: bounded retries, the pump keeps flowing --------------------- #
    await ingest_signal(brain, modality="asr", device="recorder", text="毒丸一条",
                        t=NOW + 400)
    await ingest_signal(brain, modality="asr", device="recorder", text="正常一条",
                        t=NOW + 401)
    clock["t"] = NOW + 500
    await brain.tick(t=clk())
    assert "正常一条" in heard, "one poisoned item must not block the rest"
    left = await brain.recall(kind="inbox", reinforce_on_recall=False, t=clk())
    assert len(left) == 1 and left[0].body["attempts"] == 1   # retrying, not dead yet

    clock["t"] = NOW + 600
    await brain.tick(t=clk())                                  # attempt 2 -> deadletter
    left = await brain.recall(kind="inbox", reinforce_on_recall=False, t=clk())
    assert left == []
    dead = await brain.recall(kind="deadletter", reinforce_on_recall=False, t=clk())
    assert any("毒丸" in (m.body.get("text") or "") for m in dead)

    # -- back-compat: a bare bus.ingest (no envelope) hits the "*" fallback -- #
    star: list[str] = []

    async def fallback(b, m) -> None:
        star.append(m.body.get("text", ""))

    ing.register("*", fallback)
    await brain.bus.ingest({"subject": "vincent", "kind": "inbox",
                            "body": {"text": "老入口", "at": NOW + 700}})
    clock["t"] = NOW + 800
    await brain.tick(t=clk())
    assert star == ["老入口"]

    print("F1 OK — one envelope for asr/vision/sensor, ordered pump, noise dropped, "
          "poison deadlettered, legacy ingest still flows")


if __name__ == "__main__":
    asyncio.run(run())
