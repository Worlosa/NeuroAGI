"""
G4 — the assembled product: one process, full duplex out of the box.

User story: deploy `uvicorn brain.server:app` with an extension module. A
band connects ONE websocket: frames go up (envelopes), the brain's words come
down — a critical frame is answered on the same socket within the same
exchange, words spoken while offline arrive on reconnect, and the whole
cortex (ingress/scheduler/gate/reflex/channels) is wired without touching
server code.

Requires fastapi (the [server] extra); prints SKIP when absent so the
zero-dependency suite stays runnable everywhere.
"""
import asyncio
import importlib
import os
import sys


def _sync_test() -> str:
    from fastapi.testclient import TestClient

    os.environ["BRAIN_EXTENSIONS"] = "_ext_g4"
    sys.modules.pop("brain.server", None)         # fresh import under our env
    server = importlib.import_module("brain.server")

    with TestClient(server.app) as client:
        h = client.get("/health").json()
        assert h["ok"] and h["watchers"] >= 3, h  # outbox pump + ingress + scheduler

        # full duplex on one socket: a critical frame is answered in-exchange
        with client.websocket_connect("/channel/band") as ws:
            hello = ws.receive_json()
            assert hello["type"] == "hello" and hello["backlog"] == 0
            ws.send_json({"modality": "sensor:hr", "data": {"hr": 178}})
            a, b = ws.receive_json(), ws.receive_json()
            frames = {f["type"]: f for f in (a, b)}
            assert set(frames) == {"say", "ack"}, frames
            assert "178" in frames["say"]["text"]

        # the slow path got the raw too (kind="inbox" awaits the next tick)
        rows = client.get("/recall", params={"kind": "inbox"}).json()
        assert len(rows) == 1

        # REST envelope ingest goes through the same front door (reflex included;
        # refractory suppresses a duplicate alarm)
        r = client.post("/ingest", json={"modality": "sensor:hr", "device": "band",
                                         "data": {"hr": 181}}).json()
        assert r["ok"]

        # offline: any agent/watcher can still "directly reply" via the bus;
        # the words queue and arrive on reconnect
        out = client.post("/invoke", json={"name": "channel:band", "action": "say",
                                           "args": {"text": "回来再说"}}).json()
        assert out["ok"] and not out["delivered"]
        with client.websocket_connect("/channel/band") as ws:
            a, b = ws.receive_json(), ws.receive_json()
            frames = {f["type"]: f for f in (a, b)}
            assert frames["hello"]["backlog"] == 1
            assert frames["say"]["text"] == "回来再说"

        # the registered extension capability is on the ordinary bus
        caps = {c["name"] for c in client.get("/capabilities").json()}
        assert {"alert", "policy", "channel:band", "todo"} <= caps

    return ("G4 OK — assembled server: WS full duplex (urgent answered in-exchange, "
            "backlog on reconnect), REST envelope ingest, extension wiring, "
            "cortex watchers installed")


async def run() -> None:
    try:
        import fastapi  # noqa: F401
        from fastapi.testclient import TestClient  # noqa: F401
    except ImportError:
        print("G4 SKIP — fastapi not installed (pip install '.[server]' to cover "
              "the assembled runtime)")
        return
    # TestClient is sync (it runs the app on its own portal); keep it off our loop
    msg = await asyncio.get_running_loop().run_in_executor(None, _sync_test)
    print(msg)


if __name__ == "__main__":
    asyncio.run(run())
