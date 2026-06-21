"""
外部 agent 接入 · 脑通过 kind="http" 调用一个真正的外部服务（mock FschoolAI）

证明总线的 http 传输是真的往外打、再回灌——不是进程内桩。这里用一个 ~20 行的
fastapi mock 扮演 FschoolAI（学业系统）：脑 invoke 它取学业状态，把结果 ingest 成
一条一等记忆，于是后续 recall / 任何 agent 都能用到。

    python examples/external_fschool.py     # 自动起 mock 服务，无需真 LLM

真实世界里把 endpoint 换成 FschoolAI 的地址即可；FschoolAI 也可反向 POST /ingest 回灌。
"""
from __future__ import annotations

import os
import socket
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
NEURO_ROOT = os.path.dirname(HERE)
PYAGENT_ROOT = os.environ.get("PYAGENT_ROOT", "/Users/bytedance/workspace/pyagent")
for _p in (NEURO_ROOT, PYAGENT_ROOT):  # the integrations package eager-imports pyagent
    if _p not in sys.path:
        sys.path.insert(0, _p)

from brain import Brain, InMemoryStore  # noqa: E402

from integrations.pyagent import AsyncBridge  # noqa: E402


# ---- the mock external service (stands in for FschoolAI) ------------------- #
def make_fschool_app():
    from fastapi import FastAPI

    app = FastAPI()

    @app.post("/invoke")               # the bus posts {action, args} here
    async def invoke(payload: dict):
        action, args = payload.get("action"), payload.get("args", {})
        student = args.get("student", "unknown")
        if action == "get_status":
            return {"ok": True, "student": student, "gpa": 3.6,
                    "overdue": ["数学作业3", "物理实验报告"],
                    "note": "本周专注度下降，建议关注数学。"}
        return {"ok": False, "error": f"unknown action: {action}"}

    return app


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def main() -> None:
    import uvicorn

    port = _free_port()
    config = uvicorn.Config(make_fschool_app(), host="127.0.0.1", port=port,
                            log_level="warning")
    server = uvicorn.Server(config)
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    print(f"mock FschoolAI 已在 http://127.0.0.1:{port} 启动\n")

    bridge = AsyncBridge()
    brain = Brain(InMemoryStore(), subject="vincent")

    # 1) 把 FschoolAI 注册为一个 http 能力（真·外部 agent）
    bridge.run(brain.bus.register(
        "fschool", kind="http", endpoint=f"http://127.0.0.1:{port}",
        manifest={"description": "FschoolAI 学业系统", "actions": {"get_status": {}}}))
    print("已注册外部能力：fschool (kind=http)")

    # 2) 脑 -> 外部 agent：通过 http 真实调用
    status = bridge.run(brain.bus.invoke("fschool", "get_status", {"student": "vincent"}))
    print(f"\n脑通过 http 调到 FschoolAI，返回：{status}")

    # 3) 外部 agent -> 脑：把结果回灌成一条一等记忆（会衰减、可被 recall/调度）
    bridge.run(brain.bus.ingest({
        "subject": "vincent", "kind": "observation", "source": "fschool",
        "tags": ["domain:academic", "external:fschool"], "salience": 0.7,
        "idem": "fschool-status-1",
        "body": {"text": f"FschoolAI：{', '.join(status['overdue'])} 逾期；{status['note']}"},
    }))

    # 4) 现在它就是脑里的普通记忆了
    rows = bridge.run(brain.recall(query="逾期", reinforce_on_recall=False))
    print("\n回灌后，脑里 recall 到：")
    for m in rows:
        print(f"   [{m.kind}] src={m.source} :: {m.body.get('text')}")

    print("\n要点：bus 的三种 transport（local/http/mcp）里的 http 真的能接外部系统；"
          "外部结果 ingest 后即成一等记忆，之后可被遗忘、被任何 agent 调度——内核无改动。")
    server.should_exit = True
    bridge.close()


if __name__ == "__main__":
    main()
