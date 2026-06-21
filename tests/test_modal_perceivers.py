"""
P2-1 MODAL PERCEIVERS — ASR / vision models stay OUTSIDE the kernel.

User story: Vincent's smart glasses (vision) and recorder pen (asr) push raw
signals through the SAME ingest_signal envelope. The heavy modal models do NOT
live in brain/: each is a CAPABILITY on the bus, reached only through
`bus.invoke`. A perceiver (cortex.agent_perceiver) hands each inbox envelope to
its model and files whatever text comes back as a distilled memory.

Proves the P2-1 contract:
  * the model never enters the kernel — it is reached ONLY via bus.invoke, with
    action="perceive" and the envelope payload; swapping a fake local stand-in
    for a real cross-company A2A agent is one register() line, nothing else.
  * a caption/transcript becomes a normal decayable observation (tags/salience
    from the model survive; speaker survives).
  * an empty reply ("nothing in frame") is dropped as noise.
  * a crashing model is retried then deadlettered, and never blocks the other
    modality's signals on the same tick.
"""
import asyncio

from brain import Brain, InMemoryStore
from cortex import Ingress, agent_perceiver, ingest_signal
from _util import NOW


async def run() -> None:
    store = InMemoryStore()
    brain = Brain(store, subject="vincent")
    clock = {"t": NOW}
    clk = lambda: clock["t"]

    invoked: list[tuple] = []           # every call the perceivers made TO a model

    # --- two "external" modal models, registered as bus capabilities -------- #
    # kind="local" here so the test needs no network; the perceiver reaches them
    # exactly as it would a kind="a2a" partner — invoke(name, "perceive", args).
    async def vision_svc(action, args):
        invoked.append(("vision-svc", action, args))
        image = (args.get("data") or {}).get("image")
        if image == "黑屏":
            return {"text": ""}                         # nothing in frame -> noise
        return {"text": f"画面：{image}", "tags": ["dim:视觉"], "salience": 0.7}

    async def asr_svc(action, args):
        invoked.append(("asr-svc", action, args))
        raw = args.get("text") or ""
        if "毒丸" in raw:
            raise RuntimeError("ASR model crashed")     # flaky model -> retry/deadletter
        return f"[清洗] {raw}"                            # bare string reply -> normalised

    await brain.bus.register("vision-svc", kind="local", handler=vision_svc,
                             manifest={"actions": {"perceive": {}}})
    await brain.bus.register("asr-svc", kind="local", handler=asr_svc,
                             manifest={"actions": {"perceive": {}}})

    ing = Ingress(brain, clock=clk, max_attempts=2)
    ing.register("vision", agent_perceiver("vision-svc"))
    ing.register("asr", agent_perceiver("asr-svc"))
    ing.install()

    # --- happy path: image -> caption, audio -> transcript ------------------ #
    await ingest_signal(brain, modality="vision", device="glasses",
                        data={"image": "白板上的 Q3 OKR"}, t=NOW + 10)
    await ingest_signal(brain, modality="asr", device="recorder",
                        text="下周一交季度报告", speaker="vincent", t=NOW + 20)
    await ingest_signal(brain, modality="vision", device="glasses",
                        data={"image": "黑屏"}, t=NOW + 30)      # empty reply -> noise

    clock["t"] = NOW + 60
    await brain.tick(t=clk())

    obs = await brain.recall(kind="observation", reinforce_on_recall=False, t=clk())
    obs_texts = [m.body["text"] for m in obs]
    assert "画面：白板上的 Q3 OKR" in obs_texts, obs_texts
    assert "[清洗] 下周一交季度报告" in obs_texts, obs_texts
    assert not any("黑屏" in s for s in obs_texts), "empty caption must drop as noise"

    cap = next(m for m in obs if m.body["text"].startswith("画面"))
    assert "dim:视觉" in cap.tags and "modality:vision" in cap.tags
    assert cap.salience == 0.7, "model-supplied salience must win over the default"
    spoken = next(m for m in obs if m.body["text"].startswith("[清洗]"))
    assert "speaker:vincent" in spoken.tags, "envelope speaker must survive distillation"

    # the kernel never saw a model: each was reached ONLY through bus.invoke,
    # always action="perceive", carrying the envelope payload.
    assert {c[0] for c in invoked} == {"vision-svc", "asr-svc"}
    assert all(c[1] == "perceive" for c in invoked)
    assert any((c[2].get("data") or {}).get("image") for c in invoked if c[0] == "vision-svc")
    assert any(c[2].get("text") for c in invoked if c[0] == "asr-svc")

    inbox = await brain.recall(kind="inbox", reinforce_on_recall=False, t=clk())
    assert inbox == [], "every consumed signal (caption, transcript, noise) leaves the inbox"

    # --- a flaky model: retried then deadlettered, neighbour modality unharmed -- #
    await ingest_signal(brain, modality="asr", device="recorder", text="毒丸录音",
                        t=NOW + 70)
    await ingest_signal(brain, modality="vision", device="glasses",
                        data={"image": "会议室白板"}, t=NOW + 71)

    clock["t"] = NOW + 100
    await brain.tick(t=clk())                            # asr attempt 1 fails; vision files
    obs = await brain.recall(kind="observation", reinforce_on_recall=False, t=clk())
    assert any("会议室白板" in m.body["text"] for m in obs), \
        "a crashing model must not block another modality on the same tick"
    left = await brain.recall(kind="inbox", reinforce_on_recall=False, t=clk())
    assert len(left) == 1 and left[0].body["attempts"] == 1, "poison retries, not dead yet"

    clock["t"] = NOW + 140
    await brain.tick(t=clk())                            # asr attempt 2 -> deadletter
    left = await brain.recall(kind="inbox", reinforce_on_recall=False, t=clk())
    assert left == []
    dead = await brain.recall(kind="deadletter", reinforce_on_recall=False, t=clk())
    assert any("毒丸" in (m.body.get("text") or "") for m in dead)
    assert any("RuntimeError" in (m.body.get("error") or "") for m in dead)

    print("P2-1 OK — ASR/vision models reached only via bus.invoke (one register() "
          "line swaps a fake local stand-in for a real A2A partner); captions/"
          "transcripts distilled with model tags/salience, empty replies dropped, a "
          "crashing model retried then deadlettered without harming other modalities")


if __name__ == "__main__":
    asyncio.run(run())
