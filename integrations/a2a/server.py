"""
server.py — expose a Brain as an A2A agent (zero-dependency, stdlib http.server).

This is the *server* side of "v2 supports A2A": any external company's agent (e.g.
FschoolAI) can, over the wire, read the user's brain context and push learned
signals back — without ever seeing the brain's internals. It speaks the same
faithful A2A subset as protocol.py.

Skills exposed:
    recall    args {query?, kind?, tags?, limit?}  -> list of live memories
    remember  args {body, kind?, tags?, salience?, source?, audience?, idem?}
                                                    -> {memory_id}

The brain is async; http.server is sync. We run one asyncio loop in a background
thread and submit each request's coroutine to it (run_coroutine_threadsafe), so
all brain access happens on a single loop — no cross-thread store races.

    srv = BrainA2AServer(brain, name="NeuroAGI Brain")
    base = srv.start()        # -> http://127.0.0.1:<port>
    ...                       # external agents now read/write the brain over A2A
    srv.stop()
"""
from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from . import protocol as P

CARD_PATH = "/.well-known/agent-card.json"

_BRAIN_SKILLS = [
    P.skill("recall", "Recall memories",
            "Read back the still-alive memories in the user's brain (decayed + ranked).",
            ["memory", "context", "read"]),
    P.skill("remember", "Remember a signal",
            "Write a learned abstraction/observation into the user's brain.",
            ["memory", "signal", "write"]),
]


class BrainA2AServer:
    def __init__(self, brain, *, host: str = "127.0.0.1", port: int = 0,
                 name: str = "NeuroAGI Brain",
                 description: str = "Stateful personal brain — recall context, remember signals.",
                 skills: list[dict] | None = None, token: str | None = None) -> None:
        self.brain = brain
        self.host = host
        self.port = port
        self.name = name
        self.description = description
        self.skills = skills or _BRAIN_SKILLS
        self.token = token              # if set, message/send requires Bearer <token>
        self.loop: asyncio.AbstractEventLoop | None = None
        self.httpd: ThreadingHTTPServer | None = None
        self.base_url: str = ""

    # -- lifecycle ---------------------------------------------------------- #
    def start(self) -> str:
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self._run_loop, daemon=True).start()
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):           # quiet
                pass

            def _send(self, code: int, obj: Any):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path.split("?")[0] == CARD_PATH:
                    self._send(200, server._card())
                else:
                    self._send(404, {"error": "not found"})

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                raw = self.rfile.read(n) or b"{}"
                if server.token is not None:                  # bearer required on calls
                    auth = self.headers.get("Authorization", "")
                    if auth != f"Bearer {server.token}":
                        self._send(401, P.rpc_err(None, -32001, "unauthorized: bearer required"))
                        return
                try:
                    req = json.loads(raw)
                except Exception:
                    self._send(200, P.rpc_err(None, -32700, "parse error"))
                    return
                self._send(200, server._handle_rpc(req))

        self.httpd = ThreadingHTTPServer((self.host, self.port), Handler)
        self.port = self.httpd.server_address[1]
        self.base_url = f"http://{self.host}:{self.port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self.base_url

    def stop(self) -> None:
        if self.httpd:
            self.httpd.shutdown()
        if self.loop:
            self.loop.call_soon_threadsafe(self.loop.stop)

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    # -- A2A surface -------------------------------------------------------- #
    def _card(self) -> dict:
        secure = self.token is not None
        return P.agent_card(
            name=self.name, url=self.base_url + "/", skills=self.skills,
            description=self.description,
            security_schemes=P.BEARER_SCHEME if secure else None,
            security=P.BEARER_SECURITY if secure else None,
        )

    def _handle_rpc(self, req: dict) -> dict:
        rid = req.get("id")
        if req.get("method") != "message/send":
            return P.rpc_err(rid, -32601, f"method not found: {req.get('method')}")
        try:
            msg = (req.get("params") or {}).get("message") or {}
            part = (msg.get("parts") or [{}])[0]
            data = part.get("data") or {}
            skill_id = data.get("skill")
            args = data.get("args") or {}
            result = self._run(self._dispatch(skill_id, args))
            return P.rpc_ok(rid, P.completed_task(result))
        except Exception as e:                    # surface as JSON-RPC error
            return P.rpc_err(rid, -32603, f"{type(e).__name__}: {e}")

    def _run(self, coro):
        fut = asyncio.run_coroutine_threadsafe(coro, self.loop)
        return fut.result(timeout=30)

    async def _dispatch(self, skill_id: str, args: dict) -> dict:
        if skill_id == "recall":
            rows = await self.brain.recall(
                query=args.get("query"), kind=args.get("kind"),
                tags=args.get("tags"), limit=int(args.get("limit", 20)),
            )
            return {"ok": True, "memories": [self._mem(m) for m in rows]}
        if skill_id == "remember":
            m = await self.brain.remember(
                body=args.get("body", {}), kind=args.get("kind", "observation"),
                tags=args.get("tags", []), salience=float(args.get("salience", 0.5)),
                source=args.get("source", "a2a"), audience=args.get("audience", []),
                idem=args.get("idem"),
            )
            return {"ok": True, "memory_id": m.id}
        raise KeyError(f"unknown skill: {skill_id}")

    @staticmethod
    def _mem(m) -> dict:
        return {"id": m.id, "kind": m.kind, "body": m.body, "tags": m.tags,
                "salience": m.salience, "source": m.source}
