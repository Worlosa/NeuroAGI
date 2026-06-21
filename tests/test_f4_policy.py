"""
F4 — the intervention gate: the brain speaks up, but never nags at 2am.

User story: several watchers want to reach out. The gate enforces ONE shared
discipline: trivia is dropped, quiet-hours interventions are DEFERRED to the
morning (and re-checked then — via the ordinary scheduler, not new machinery),
the same matter respects a cooldown, and there is a hard daily budget that
resets the next day. High-side-effect actions need explicit user consent.

Proves: proactive intervention is governed centrally; deferral re-enters the
gate; policy state is just memories (kind="policy" / kind="schedule").
"""
import asyncio

from brain import Brain, InMemoryStore
from cortex import PolicyGate, confirm_pending, file_pending_action, install_scheduler
from _util import NOW, DAY

H = 3600.0


async def run() -> None:
    brain = Brain(InMemoryStore(), subject="vincent")
    clock = {"t": NOW}
    clk = lambda: clock["t"]

    sent: list[str] = []

    async def notify(action, args):
        sent.append(args.get("text", ""))
        return {"ok": True}

    await brain.bus.register("notify", kind="local", handler=notify,
                             manifest={"internal": True, "actions": {"send": {}}})

    gate = PolicyGate(brain, quiet=(22.0, 8.0), daily_budget=2, min_importance=0.3,
                      cooldown=H, clock=clk, day_anchor=NOW)
    await gate.install()
    install_scheduler(brain, clock=clk)

    # 1) importance floor: trivia never interrupts
    r = await gate.invoke("notify", "send", {"text": "x"}, importance=0.1)
    assert r == {"ok": False, "blocked": "importance"} and sent == []

    # 2) daytime, important -> allowed
    clock["t"] = NOW + 9 * H
    r = await gate.invoke("notify", "send", {"text": "a"}, importance=0.9, dedup_key="k1")
    assert r["ok"] and sent == ["a"]

    # 3) same matter again within cooldown -> blocked
    clock["t"] = NOW + 9.5 * H
    r = await gate.invoke("notify", "send", {"text": "a2"}, importance=0.9, dedup_key="k1")
    assert r["blocked"] == "cooldown" and sent == ["a"]

    # 4) different matter -> allowed; that exhausts the daily budget (2)
    r = await gate.invoke("notify", "send", {"text": "b"}, importance=0.9, dedup_key="k2")
    assert r["ok"] and sent == ["a", "b"]
    r = await gate.invoke("notify", "send", {"text": "c"}, importance=0.9, dedup_key="k3")
    assert r["blocked"] == "budget" and sent == ["a", "b"]

    # 5) the budget resets the next day
    clock["t"] = NOW + DAY + 9 * H
    r = await gate.invoke("notify", "send", {"text": "c"}, importance=0.9, dedup_key="k3")
    assert r["ok"] and sent == ["a", "b", "c"]

    # 6) quiet hours: deferred (not dropped), and NOT stacked twice
    clock["t"] = NOW + DAY + 22.5 * H
    r = await gate.invoke("notify", "send", {"text": "晚安前的念头"},
                          importance=0.9, dedup_key="k4")
    assert not r["ok"] and r["deferred_until"] == NOW + 2 * DAY + 8 * H
    r2 = await gate.invoke("notify", "send", {"text": "晚安前的念头"},
                           importance=0.9, dedup_key="k4")
    assert r2["deferred_until"] == r["deferred_until"]
    scheds = await brain.recall(kind="schedule", reinforce_on_recall=False, t=clk())
    pending = [s for s in scheds if s.body["cap"] == "policy" and not s.body["fired"]]
    assert len(pending) == 1, "same matter must not stack deferrals"
    assert sent == ["a", "b", "c"]

    # 7) morning tick: the scheduler re-enters the gate, which now allows it
    clock["t"] = NOW + 2 * DAY + 8.5 * H
    await brain.tick(t=clk())
    assert sent == ["a", "b", "c", "晚安前的念头"], sent

    # 8) high-side-effect: pending until the user explicitly approves
    orders: list[dict] = []

    async def damai(action, args):
        orders.append(args)
        return {"ok": True, "order": "tkt-1"}

    await brain.bus.register("damai", kind="local", handler=damai,
                             manifest={"actions": {"buy": {"confirm": True}}})
    pm = await file_pending_action(brain, "damai", "buy", {"show": "狮子王"},
                                   source="triage", t=clk())
    assert orders == [], "filing must not execute"
    res = await confirm_pending(brain, pm.id, approve=True)
    assert res["ok"] and orders == [{"show": "狮子王"}]
    res2 = await confirm_pending(brain, pm.id, approve=True)
    assert not res2["ok"], "a resolved pending action must not run twice"

    print("F4 OK — importance/quiet/cooldown/budget enforced centrally; deferral "
          "re-enters the gate via the ordinary scheduler; consent gates side effects")


if __name__ == "__main__":
    asyncio.run(run())
