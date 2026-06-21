"""Extension module used by test_g4_server_runtime — proves BRAIN_EXTENSIONS
wiring: registers an alert capability and one urgent heart-rate reflex rule."""
from __future__ import annotations


async def setup(rt) -> None:
    async def alert(action, args):
        return {"ok": True, "paged": args}

    await rt.brain.bus.register("alert", kind="local", handler=alert,
                                manifest={"internal": True, "actions": {"page": {}}})

    rt.reflex.rule("sensor:hr", lambda body: {
        "say": f"心率 {body['data']['hr']}，请立刻休息",
        "cap": "alert", "action": "page", "args": {"hr": body["data"]["hr"]},
        "importance": 0.97, "key": "hr-high",
    } if (body.get("data") or {}).get("hr", 0) >= 160 else None)
