"""
G2 — the outbound half of full duplex: the brain speaks whenever it wants.

User story: the brain has things to say at all hours; devices come and go.
Words spoken while a device is offline must arrive on reconnect — in order —
unless they have gone stale, in which case they quietly stop being worth
saying. Any watcher or agent must be able to "directly reply" by invoking
channel:<device> on the ordinary bus.

Proves: outbox-as-memory queueing, flush-on-attach, immediate delivery when
live, per-device targeting, broadcast, the capability path, and stale decay.
"""
import asyncio

from brain import Brain, InMemoryStore
from cortex import Channels
from _util import NOW, DAY


async def run() -> None:
    brain = Brain(InMemoryStore(), subject="vincent")
    clock = {"t": NOW}
    clk = lambda: clock["t"]
    channels = Channels(brain, clock=clk)
    channels.install()                            # heartbeat re-flush (belt+braces)

    # 1) nobody connected: say() queues, never raises
    r = await channels.say("早上记得吃药", device="phone", importance=0.7)
    assert r["ok"] and not r["delivered"]
    pending = [m for m in await brain.recall(kind="outbox", reinforce_on_recall=False,
                                             t=clk()) if m.body["status"] == "pending"]
    assert len(pending) == 1

    # 2) the device comes online: the backlog arrives on attach, in order
    heard: list[str] = []

    async def phone(payload):
        heard.append(payload["text"])

    await channels.say("第二句", device="phone", importance=0.7)
    n = await channels.attach("phone", phone)
    assert n == 2 and heard == ["早上记得吃药", "第二句"]
    alive = await brain.recall(kind="outbox", reinforce_on_recall=False, t=clk())
    assert alive == [], "delivered words are soft-forgotten (audit only)"

    # 3) connected: delivery is immediate
    r = await channels.say("现在说", device="phone")
    assert r["delivered"] and heard[-1] == "现在说"

    # 4) direct reply as a capability: anything on the bus can speak
    out = await brain.bus.invoke("channel:phone", "say", {"text": "经由总线"})
    assert out["delivered"] and heard[-1] == "经由总线"

    # 5) targeting: words for the band do not reach the phone
    await channels.say("只给手环", device="band")
    assert "只给手环" not in heard

    # 6) the band attaches (gets its backlog); device=None broadcasts to everyone
    band_heard: list[str] = []

    async def band(payload):
        band_heard.append(payload["text"])

    await channels.attach("band", band)
    assert band_heard == ["只给手环"]
    await channels.say("大家好")
    assert heard[-1] == "大家好" and band_heard[-1] == "大家好"

    # 7) detach: the capability keeps WORKING — words queue, reconnect delivers
    channels.detach("phone")
    out = await brain.bus.invoke("channel:phone", "say", {"text": "回来再说"})
    assert out["ok"] and not out["delivered"]
    await channels.attach("phone", phone)
    assert heard[-1] == "回来再说"

    # 8) a stale undelivered utterance decays instead of arriving 40 days late
    channels.detach("phone")
    channels.detach("band")
    await channels.say("过期的小提醒", device="phone", importance=0.3)
    clock["t"] = NOW + 40 * DAY
    await channels.attach("phone", phone)
    assert heard[-1] == "回来再说", "stale words must fade, not ambush the user"

    print("G2 OK — outbox queues as memories, flushes on attach in order, targets "
          "and broadcasts, speaks via bus capability, stale words decay away")


if __name__ == "__main__":
    asyncio.run(run())
