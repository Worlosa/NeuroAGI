"""
G3 — urgency: an emergency does not wait for morning, but it is never free.

User story: the gate's discipline (quiet hours / cooldown / budget) protects
the user from nagging — and would kill a heart-rate alarm at 2am. Importance
at or above `urgent_at` bypasses all three checks. It is still logged, and it
still consumes the daily budget: an interruption is an interruption.

Proves: urgent bypasses quiet+cooldown+budget; normal traffic is unaffected;
urgent fires are audited and budget-counted.
"""
import asyncio

from brain import Brain, InMemoryStore
from cortex import PolicyGate
from _util import NOW

H = 3600.0


async def run() -> None:
    brain = Brain(InMemoryStore(), subject="vincent")
    clock = {"t": NOW + 9 * H}                   # daytime first
    clk = lambda: clock["t"]

    sent: list[str] = []

    async def notify(action, args):
        sent.append(args.get("text", ""))
        return {"ok": True}

    await brain.bus.register("notify", kind="local", handler=notify,
                             manifest={"internal": True, "actions": {"send": {}}})

    gate = PolicyGate(brain, quiet=(22.0, 8.0), daily_budget=1, urgent_at=0.9,
                      cooldown=H, clock=clk, day_anchor=NOW)
    await gate.install()

    # 1) urgent in daytime: passes, marked urgent
    r = await gate.invoke("notify", "send", {"text": "A"}, importance=0.95,
                          dedup_key="hr")
    assert r["ok"] and r.get("urgent") and sent == ["A"]

    # 2) urgent again, same key, inside the cooldown: still passes
    clock["t"] += 300
    r = await gate.invoke("notify", "send", {"text": "B"}, importance=0.95,
                          dedup_key="hr")
    assert r["ok"] and sent == ["A", "B"]

    # 3) the day's budget (1) is long gone — urgent does not care
    r = await gate.invoke("notify", "send", {"text": "C"}, importance=0.9,
                          dedup_key="other")
    assert r["ok"] and sent == ["A", "B", "C"], "urgent_at is inclusive"

    # 4) ...but normal traffic pays for it: blocked by the budget urgent consumed
    r = await gate.invoke("notify", "send", {"text": "n"}, importance=0.8,
                          dedup_key="k-norm")
    assert r["blocked"] == "budget" and len(sent) == 3

    # 5) 23:00 — urgent bypasses quiet hours; near-urgent does not
    clock["t"] = NOW + 23 * H
    r = await gate.invoke("notify", "send", {"text": "夜里告警"}, importance=0.97,
                          dedup_key="hr2")
    assert r["ok"] and sent[-1] == "夜里告警"
    r = await gate.invoke("notify", "send", {"text": "明早再说"}, importance=0.89,
                          dedup_key="k-eve")
    assert not r["ok"] and "deferred_until" in r, "0.89 < urgent_at must defer"

    # 6) every urgent fire is on the record
    logs = await brain.recall(kind="policy", limit=100,
                              reinforce_on_recall=False, t=clk())
    assert len([l for l in logs if l.body.get("reason") == "urgent"]) == 4

    print("G3 OK — urgent bypasses quiet/cooldown/budget (inclusive threshold), "
          "still logged and budget-counted; sub-urgent traffic keeps its manners")


if __name__ == "__main__":
    asyncio.run(run())
