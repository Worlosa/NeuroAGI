"""
A2A 端到端验证 · 大脑(v2, Python) ⇄ FschoolAI(独立 agent, Node) 跨进程/跨语言打通

证明 "把 FschoolAI 改成 A2A agent、挂到 neuroagi-core-v2 上" 真的能调用，覆盖三个
trajectory 场景（数据全部来自 ../FschoolAI-/trajectories）：

  场景 01 · 作业辅导    脑 →A2A→ fetch_assignment_context 取学业上下文；
                       FschoolAI →A2A→ 脑.remember 回灌（双向）
  场景 02 · 主动干预    脑心跳 tick → watcher 拉 get_student_state → 判定风险 →
                       A2A→ deliver_intervention 投递 nudge，并记一条可审计的干预记忆
  场景 04 · 夜间反思    脑 →A2A→ get_today_activity 取当日学业活动 → 合成一条 reflection
                       （跨域：学业活动驱动反思）

两个 agent 只通过 A2A（Agent Card 发现 + JSON-RPC message/send）交互，跨进程、跨语言、
互不暴露内部 —— 两家独立公司在 v2 上的对接形态。

    python examples/a2a_fschool.py          # 自动拉起 Node agent，无需任何依赖（需本机有 node）
"""
from __future__ import annotations

import asyncio
import json
import os
import secrets
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
NEURO_ROOT = os.path.dirname(HERE)
if NEURO_ROOT not in sys.path:
    sys.path.insert(0, NEURO_ROOT)

FSCHOOL_AGENT = os.environ.get(
    "FSCHOOL_A2A_SERVER",
    os.path.join(NEURO_ROOT, "..", "FschoolAI-", "a2a-agent", "server.js"),
)

from brain import Brain, InMemoryStore                       # noqa: E402
from integrations.a2a import BrainA2AServer                  # noqa: E402

PERSON = "uuid-alex"


def start_node_agent(brain_url: str, fschool_token: str, brain_token: str) -> tuple[subprocess.Popen, str]:
    """Spawn the FschoolAI Node A2A agent; return (proc, base_url). Reads its ready line.

    A2A_TOKEN      = the bearer this agent REQUIRES on inbound calls (brain must present it).
    BRAIN_A2A_TOKEN= the bearer this agent PRESENTS when calling back into the brain.
    """
    if not os.path.exists(FSCHOOL_AGENT):
        raise FileNotFoundError(
            f"FschoolAI A2A agent not found at {FSCHOOL_AGENT}. "
            f"Set FSCHOOL_A2A_SERVER to its server.js path."
        )
    env = dict(os.environ, BRAIN_A2A_URL=brain_url, PORT="0",
               A2A_TOKEN=fschool_token, BRAIN_A2A_TOKEN=brain_token)
    proc = subprocess.Popen(
        ["node", FSCHOOL_AGENT], env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    deadline = time.time() + 10
    while time.time() < deadline:
        line = proc.stdout.readline()
        if not line:
            if proc.poll() is not None:
                raise RuntimeError(f"node agent exited early:\n{proc.stderr.read()}")
            continue
        try:
            info = json.loads(line.strip())
            if info.get("ready"):
                return proc, info["base_url"]
        except json.JSONDecodeError:
            continue
    raise TimeoutError("node agent did not report ready in time")


# --------------------------------------------------------------------------- #
# 场景 00 · 鉴权（bearer）：无 token 被拒，带 token 放行
# --------------------------------------------------------------------------- #
async def scenario_00_auth(brain: Brain, fschool_base: str) -> bool:
    print("\n=== 场景 00 · A2A 鉴权（Card securitySchemes + bus 带 bearer）===")
    # 负例：注册一个不带 token 的能力，调用应被 FschoolAI 以 401 拒绝
    await brain.bus.register("fschool_noauth", kind="a2a", endpoint=fschool_base,
                             manifest={"description": "no token"})
    bad = await brain.bus.invoke("fschool_noauth", "get_student_state", {"person_id": PERSON})
    rejected = not bad.get("ok")
    print(f"   无 token 调用 → {'被拒 ✓' if rejected else '竟然通过 ✗'} ({bad.get('error')})")

    # 正例：带正确 token 的 'fschool' 能力（main 已注册）应放行
    good = await brain.bus.invoke("fschool", "get_student_state", {"person_id": PERSON})
    allowed = bool(good.get("ok"))
    print(f"   带 bearer 调用 → {'放行 ✓' if allowed else '被拒 ✗'}")
    return rejected and allowed


# --------------------------------------------------------------------------- #
# 场景 01 · 作业辅导（双向 A2A）
# --------------------------------------------------------------------------- #
async def scenario_01_roundtrip(brain: Brain) -> bool:
    print("\n=== 场景 01 · 作业辅导（双向 A2A round-trip）===")
    print("① 方向 A · 脑 →A2A→ FschoolAI.fetch_assignment_context")
    res = await brain.bus.invoke(
        "fschool", "fetch_assignment_context",
        {"person_id": PERSON, "course_filter": "PSYC"},
    )
    assert res.get("ok"), f"A2A invoke failed: {res}"
    a = res.get("assignment", {})
    print(f"   ← 取回（trajectory '{res.get('from')}'）：{a.get('title')} | 上次 {res.get('past_grade')} 分")

    print("② 脑把这条学业上下文 ingest 成一条会衰减的记忆")
    await brain.bus.ingest({
        "subject": PERSON, "kind": "observation", "source": "fschool-fetch",
        "tags": ["domain:academic", "external:fschool"], "salience": 0.7,
        "idem": f"academic-fetch-{PERSON}",
        "body": {"text": f"FschoolAI: {a.get('title')}；上次 {res.get('past_grade')} 分，{res.get('past_feedback')}"},
    })

    print("③ 方向 B · 等 Node agent 通过 A2A 调脑的 remember 回灌…")
    impression = None
    for _ in range(30):
        rows = await brain.recall(query="FschoolAI", limit=20, reinforce_on_recall=False)
        impression = next((m for m in rows if m.source == "fschool"), None)
        if impression:
            break
        await asyncio.sleep(0.1)

    rows = await brain.recall(limit=20, reinforce_on_recall=False)
    ok_a = any(m.source == "fschool-fetch" for m in rows)
    ok_b = impression is not None
    print(f"   方向 A（脑→FschoolAI 取数据）{'✓' if ok_a else '✗'} | "
          f"方向 B（FschoolAI→脑 回灌）{'✓' if ok_b else '✗'}")
    return ok_a and ok_b


# --------------------------------------------------------------------------- #
# 场景 02 · 主动干预（脑心跳 → A2A 拉状态 → A2A 投递 nudge）
# --------------------------------------------------------------------------- #
async def scenario_02_proactive(brain: Brain) -> bool:
    print("\n=== 场景 02 · 主动干预（tick → A2A 拉状态 → A2A 投递）===")
    captured: dict = {}

    @brain.watch
    async def proactive_check(b: Brain):
        state = await b.bus.invoke("fschool", "get_student_state", {"person_id": PERSON})
        if not state.get("ok"):
            return
        # 风险判定是脑的推断（FschoolAI 只给 raw 事实）：临期 + 今天没碰 = 回避
        hours = state.get("hours_remaining") or 99
        risk = hours < 8 and not state.get("opened_today") and (state.get("study_sessions_today") or 0) == 0
        captured["state"] = state
        if not risk:
            return
        prior = await b.recall(kind="intervention", limit=5, reinforce_on_recall=False)
        if any(m.body.get("deadline") == state.get("most_urgent") for m in prior):
            return                                       # 已干预过这个 deadline，不唠叨
        msg = (f"Hey Alex — {state['most_urgent']} 还剩 {hours}h。"
               f"先花 10 分钟把提纲列出来？我帮你把结构搭好。")
        res = await b.bus.invoke("fschool", "deliver_intervention", {
            "person_id": PERSON, "message": msg,
            "intervention_type": "deadline_approaching_avoidance",
        })
        captured["delivery"] = res
        await b.remember(
            {"text": msg, "deadline": state.get("most_urgent"), "delivery": res.get("delivery_method")},
            kind="intervention", source="brain", salience=0.8,
            idem=f"intervene-{state.get('most_urgent')}",
        )

    print("① 脑心跳 tick()（无人提问，脑自己出手）")
    await brain.tick()

    state = captured.get("state", {})
    delivery = captured.get("delivery", {})
    print(f"   拉到学业状态：{state.get('most_urgent')} 剩 {state.get('hours_remaining')}h，"
          f"今日打开={state.get('opened_today')} 学习次数={state.get('study_sessions_today')}")
    rows = await brain.recall(kind="intervention", limit=5, reinforce_on_recall=False)
    ok_pull = bool(state.get("ok"))
    ok_deliver = delivery.get("delivered") is True and delivery.get("delivery_method") == "next_app_open"
    ok_record = any(m.kind == "intervention" for m in rows)
    if ok_deliver:
        print(f"   FschoolAI 已投递（{delivery.get('delivery_method')}）；脑也记了一条 intervention 记忆")
    print(f"   拉状态 {'✓' if ok_pull else '✗'} | 投递 {'✓' if ok_deliver else '✗'} | "
          f"可审计记录 {'✓' if ok_record else '✗'}")
    return ok_pull and ok_deliver and ok_record


# --------------------------------------------------------------------------- #
# 场景 04 · 夜间反思（脑 → A2A 拉当日学业活动 → 合成 reflection）
# --------------------------------------------------------------------------- #
async def scenario_04_reflection(brain: Brain) -> bool:
    print("\n=== 场景 04 · 夜间反思（A2A 拉当日活动 → 合成跨域反思）===")
    print("① 脑 →A2A→ FschoolAI.get_today_activity")
    act = await brain.bus.invoke("fschool", "get_today_activity",
                                 {"person_id": PERSON, "date": "2025-06-10"})
    assert act.get("ok"), f"A2A invoke failed: {act}"
    signals = act.get("signals", [])
    sessions = [s for s in signals if s.get("type") == "study_session"]
    total_min = sum(s.get("duration_min", 0) for s in sessions)
    sub = act.get("assignment_submitted") or next(
        (s for s in signals if s.get("type") == "assignment_submitted"), None)
    early = bool(sub and (sub.get("early_by_hours") or sub.get("early_hours") or sub.get("submitted_early")))

    print(f"   今日 {len(sessions)} 次学习共 {total_min} 分钟；提前提交={early}")
    summary = (f"今日 {len(sessions)} 次学习共 {total_min} 分钟"
               + ("；作业提前提交（6 周来首次，正向信号）" if early else ""))
    tomorrow = "STATS 110 临近，建议明早 11 点前专注 60 分钟。"

    print("② 脑把当日学业活动合成成一条 reflection 记忆（跨域）")
    m = await brain.remember(
        {"summary": summary, "tomorrow_suggestion": tomorrow,
         "study_minutes": total_min, "early_submission": early},
        kind="reflection", source="brain", salience=0.7, idem="reflection-2025-06-10",
    )
    rows = await brain.recall(kind="reflection", limit=5, reinforce_on_recall=False)
    ok = any(r.id == m.id for r in rows) and total_min > 0 and early
    print(f"   reflection：{summary}")
    print(f"   写入并 recall 到，且由真实学业活动驱动 {'✓' if ok else '✗'}")
    return ok


def main() -> int:
    brain = Brain(InMemoryStore(), subject=PERSON)
    # two per-partner bearer tokens (in prod: OAuth2 / a secret manager, not literals)
    brain_token = secrets.token_urlsafe(16)      # what the brain requires on inbound calls
    fschool_token = secrets.token_urlsafe(16)    # what FschoolAI requires on inbound calls

    print("启动大脑的 A2A server（v2 暴露成 A2A agent：技能 recall / remember；要求 bearer）…")
    srv = BrainA2AServer(brain, name="NeuroAGI Brain", token=brain_token)
    brain_url = srv.start()
    print(f"   brain A2A: {brain_url}")

    print("拉起 FschoolAI 的 Node A2A agent（要求 bearer；回调脑也带 bearer）…")
    proc, fschool_base = start_node_agent(brain_url, fschool_token, brain_token)
    print(f"   fschool A2A: {fschool_base}")

    results: dict[str, bool] = {}
    try:
        async def run():
            # the authed capability carries FschoolAI's bearer in its manifest
            await brain.bus.register("fschool", kind="a2a", endpoint=fschool_base,
                                     manifest={"description": "FschoolAI 学业 A2A agent",
                                               "auth_token": fschool_token})
            results["00 鉴权"] = await scenario_00_auth(brain, fschool_base)
            results["01 作业辅导"] = await scenario_01_roundtrip(brain)
            results["02 主动干预"] = await scenario_02_proactive(brain)
            results["04 夜间反思"] = await scenario_04_reflection(brain)
        asyncio.run(run())
    finally:
        srv.stop()
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()

    print("\n—— 汇总 ——")
    for name, ok in results.items():
        print(f"   场景 {name}: {'✓ PASS' if ok else '✗ FAIL'}")
    all_ok = all(results.values()) and len(results) == 4
    print(f"\n{'✓ 全部场景通过' if all_ok else '✗ 有场景失败'}：两边只通过 A2A 交互，"
          "跨进程、跨语言（Python⇄Node）、互不暴露内部。")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
