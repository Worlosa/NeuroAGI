"""
G1 — the reflex arc: a critical signal acts IN the ingest call, not on tick.

User story: it is 23:00. Vincent's band streams heart rate once a minute.
At hr=178 the brain must speak NOW — push to the band, page the alert
capability — bypassing quiet hours, without waiting for the next heartbeat.
And it must not re-alarm every minute while the crisis persists, must keep
filing the raw stream for the slow path, and a buggy rule must never block
the front door.

Proves: the fast path is synchronous at the ingress; urgency bypasses the
gate; refractory dedup is memory-backed; the slow path still gets everything.
"""
import asyncio

from brain import Brain, InMemoryStore
from cortex import Channels, PolicyGate, Reflex, ingest_signal, install_scheduler
from _util import NOW

H = 3600.0


async def run() -> None:
    brain = Brain(InMemoryStore(), subject="vincent")
    clock = {"t": NOW + 23 * H}                  # 23:00 — deep in quiet hours
    clk = lambda: clock["t"]

    paged: list[dict] = []

    async def alert(action, args):
        paged.append(args)
        return {"ok": True}

    await brain.bus.register("alert", kind="local", handler=alert,
                             manifest={"internal": True, "actions": {"page": {}}})

    channels = Channels(brain, clock=clk)
    gate = PolicyGate(brain, quiet=(22.0, 8.0), daily_budget=2, urgent_at=0.9,
                      clock=clk, day_anchor=NOW)
    await gate.install()
    install_scheduler(brain, clock=clk)
    reflex = Reflex(brain, gate=gate, channels=channels, refractory=600.0, clock=clk)

    band_heard: list[str] = []

    async def band_send(payload):
        band_heard.append(payload["text"])

    await channels.attach("band", band_send)

    reflex.rule("sensor:hr", lambda body: {
        "say": f"心率 {body['data']['hr']}，立刻停下休息",
        "cap": "alert", "action": "page", "args": {"hr": body["data"]["hr"]},
        "importance": 0.97, "key": "hr-high",
    } if (body.get("data") or {}).get("hr", 0) >= 160 else None)

    # 1) a normal reading: no reaction, but it still lands in the inbox
    await ingest_signal(brain, modality="sensor:hr", device="band",
                        data={"hr": 72}, t=clk(), reflex=reflex)
    assert paged == [] and band_heard == []

    # 2) hr=178 at 23:00: fires inside the ingest call — no tick was ever run —
    #    and the urgency bypasses quiet hours on the gate
    await ingest_signal(brain, modality="sensor:hr", device="band",
                        data={"hr": 178}, t=clk(), reflex=reflex)
    assert paged == [{"hr": 178}], paged
    assert band_heard == ["心率 178，立刻停下休息"]
    inbox = await brain.recall(kind="inbox", reinforce_on_recall=False, t=clk())
    assert len(inbox) == 2, "the fast path must not consume the slow path's input"

    # 3) the crisis persists: refractory suppresses the repeat alarm
    clock["t"] += 60
    await ingest_signal(brain, modality="sensor:hr", device="band",
                        data={"hr": 181}, t=clk(), reflex=reflex)
    assert len(paged) == 1 and len(band_heard) == 1

    # 4) past the refractory window, a fresh crisis fires again (and the gate's
    #    cooldown does not block it — urgent bypasses that too)
    clock["t"] += 700
    await ingest_signal(brain, modality="sensor:hr", device="band",
                        data={"hr": 175}, t=clk(), reflex=reflex)
    assert len(paged) == 2 and len(band_heard) == 2

    # 5) a broken rule never blocks ingress
    reflex.rule("asr", lambda body: 1 / 0)
    m = await ingest_signal(brain, modality="asr", device="pen",
                            text="随便说点什么", t=clk(), reflex=reflex)
    assert m.id is not None

    # 6) every fire is auditable as a kind="reflex" memory
    logs = await brain.recall(kind="reflex", reinforce_on_recall=False, t=clk())
    assert len([l for l in logs if l.body.get("key") == "hr-high"]) == 2

    # 7) a merely-eager reflex (below urgent) still queues politely at night
    reflex.rule("vision", lambda body: {
        "cap": "alert", "action": "page", "args": {"v": 1},
        "importance": 0.6, "key": "lights-on",
    } if body.get("text") == "灯还亮着" else None)
    await ingest_signal(brain, modality="vision", device="cam",
                        text="灯还亮着", t=clk(), reflex=reflex)
    assert len(paged) == 2, "non-urgent reflex must respect quiet hours"
    scheds = await brain.recall(kind="schedule", reinforce_on_recall=False, t=clk())
    assert any(s.body["cap"] == "policy" and not s.body["fired"] for s in scheds), \
        "the polite reflex should be deferred to morning via the gate"

    print("G1 OK — reflex fires in the ingest call (no tick), urgent bypasses the "
          "gate, refractory stops re-alarms, slow path untouched, bad rules isolated")


if __name__ == "__main__":
    asyncio.run(run())
