"""
全部 10 个 trajectory 能否迁移到新架构（v2 brain + A2A）的可运行验证。

每个场景跑通它的核心交互形态并断言，证明 FschoolAI 的历史 trajectory 都能落到
"有状态脑（remember/recall + 多用户 + 共享空间 + 心跳）+ A2A 总线（跨公司技能）" 上。

  学业组 01–07  真实 A2A（脑 ⇄ FschoolAI Node agent）+ v2 多用户/共享空间
  Web5 组 08–10 脑侧数据流（身份=subject、claims=recall+派生、迁移=导出记忆）；
                加密/DID/DWN/VC/ZK 是【外部服务】——这里建模成总线上的一个 agent（stub），
                明确不实现密码学（也不该在脑内核里实现）。

    python examples/a2a_trajectories.py        # 自动拉起 Node agent，需本机有 node

诚实裁决见每行输出与文末汇总。
"""
from __future__ import annotations

import asyncio
import os
import secrets
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
NEURO_ROOT = os.path.dirname(HERE)
for p in (NEURO_ROOT, HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

from brain import Brain, InMemoryStore                 # noqa: E402
from integrations.a2a import BrainA2AServer            # noqa: E402
from a2a_fschool import start_node_agent               # noqa: E402  (reuse the spawner)

ROOM = "room:psyc201"
LIB = "library:psyc201"


# --- a stand-in for the external Web5 services (ION/DWN/VC/ZK). -------------- #
# In production each is its OWN A2A agent on the bus (kind="a2a"); the crypto is
# NOT the brain's job. We register it as a local stub so the data-flow is runnable.
async def web5_service(action: str, args: dict) -> dict:
    if action == "register_did":
        who = args.get("person", "x")
        return {"ok": True, "did": f"did:ion:EiD_{who}", "dwn": f"https://dwn.example/{who}"}
    if action == "issue_credential":
        claims = args.get("claims", {})
        return {"ok": True, "credential_id": f"vbc-{abs(hash(str(claims))) % 10**6}",
                "format": "W3C-VC (stub)", "claims": claims}
    if action == "migrate_brain":
        return {"ok": True, "migrated": args.get("count", 0), "wallet": "did:ion:wallet-stub"}
    return {"ok": False, "error": f"unknown web5 action: {action}"}


# =========================== 学业组 01–07 ================================== #
async def traj_01(alex: Brain) -> bool:
    print("\n[01 作业辅导] 脑 →A2A→ fetch_assignment_context → ingest 成记忆")
    res = await alex.bus.invoke("fschool", "fetch_assignment_context",
                                {"person_id": "uuid-alex", "course_filter": "PSYC"})
    a = res.get("assignment", {})
    await alex.bus.ingest({"subject": "uuid-alex", "kind": "observation", "source": "fschool-fetch",
                           "tags": ["domain:academic"], "salience": 0.7, "idem": "t01",
                           "body": {"text": a.get("title")}})
    rows = await alex.recall(kind="observation", reinforce_on_recall=False)
    ok = res.get("ok") and any(m.source == "fschool-fetch" for m in rows)
    print(f"   {a.get('title')} → {'✓' if ok else '✗'}")
    return ok


async def traj_02(alex: Brain) -> bool:
    print("\n[02 主动干预] tick → A2A 拉状态 → A2A 投递 nudge（脑主动）")
    got: dict = {}

    @alex.watch
    async def check(b: Brain):
        st = await b.bus.invoke("fschool", "get_student_state", {"person_id": "uuid-alex"})
        if st.get("ok") and (st.get("hours_remaining") or 99) < 8 and not st.get("opened_today"):
            got["d"] = await b.bus.invoke("fschool", "deliver_intervention",
                                          {"person_id": "uuid-alex", "message": "先列个提纲？",
                                           "intervention_type": "deadline_avoidance"})
            await b.remember({"text": "nudge", "deadline": st.get("most_urgent")},
                             kind="intervention", source="brain", idem="t02")

    await alex.tick()
    ok = got.get("d", {}).get("delivered") is True
    print(f"   投递({got.get('d',{}).get('delivery_method')}) → {'✓' if ok else '✗'}")
    return ok


async def traj_03(alex: Brain, ben: Brain) -> bool:
    print("[03 图书馆共享] 脑 →A2A→ sync_library_content → 写【共享】知识(audience=*) → 同学可读")
    lib = await alex.bus.invoke("fschool", "sync_library_content", {"course": "PSYC201"})
    concepts = lib.get("concepts", [])
    for c in concepts:                                   # 学到的概念进【共享库 scope】，公开可读
        await alex.remember({"concept": c, "course": "PSYC201"}, kind="knowledge",
                            subject=LIB, audience=["*"], idem=f"lib-{c}")
    seen = await ben.recall(query="attachment_theory", reinforce_on_recall=False)   # 另一个学生
    ok = lib.get("ok") and lib.get("is_first_sync") and any(m.subject == LIB for m in seen)
    print(f"   写入 {len(concepts)} 个概念到 {LIB}；Ben 能读到共享知识 → {'✓' if ok else '✗'}")
    return ok


async def traj_04(alex: Brain) -> bool:
    print("[04 夜间反思] 脑 →A2A→ get_today_activity → 合成跨域 reflection")
    act = await alex.bus.invoke("fschool", "get_today_activity", {"person_id": "uuid-alex"})
    sessions = [s for s in act.get("signals", []) if s.get("type") == "study_session"]
    total = sum(s.get("duration_min", 0) for s in sessions)
    sub = act.get("assignment_submitted")
    m = await alex.remember({"summary": f"{len(sessions)} 次学习共 {total} 分钟",
                             "early_submission": bool(sub)}, kind="reflection", idem="t04")
    rows = await alex.recall(kind="reflection", reinforce_on_recall=False)
    ok = act.get("ok") and total > 0 and any(r.id == m.id for r in rows)
    print(f"   {total} 分钟学习；提前提交={bool(sub)} → {'✓' if ok else '✗'}")
    return ok


async def traj_05(alex: Brain, priya: Brain, ben: Brain, room: Brain) -> bool:
    print("[05 自习室] 多用户：3 个脑 + 共享 room scope；批量读 → 找专家 → 写共享解释")
    await alex.remember({"concept": "attachment_theory", "mastery": 0.62}, kind="mastery", idem="m-alex")
    await priya.remember({"concept": "attachment_theory", "mastery": 0.85, "note": "wrote Bowlby paper"},
                         kind="mastery", idem="m-priya")
    await ben.remember({"concept": "attachment_theory", "mastery": 0.40}, kind="mastery", idem="m-ben")
    masteries = await room.recall(kind="mastery", reinforce_on_recall=False)        # batchReadBrainContexts
    expert = max(masteries, key=lambda m: m.body.get("mastery", 0))
    await room.remember({"text": "Attachment theory 由 Priya 领讲（专家）", "expert": expert.subject},
                        kind="lesson", idem="t05")
    heard = await ben.recall(kind="lesson", reinforce_on_recall=False)              # 共享空间可读
    ok = expert.subject == "uuid-priya" and any(m.subject == ROOM for m in heard)
    print(f"   专家={expert.subject}(mastery {expert.body.get('mastery')})；Ben 读到群体解释 → {'✓' if ok else '✗'}")
    return ok


async def traj_06(alex: Brain) -> bool:
    print("[06 课程生成] FschoolAI 给课程概念表(raw) + 脑持有 mastery → 脑算缺口 → 生成 lesson")
    # 脑侧：mastery 是 learned abstraction（seed 代表已学到的状态，属于 brain.knowledge）
    for concept, m in {"central_limit_theorem": 0.20, "normal_distribution": 0.35,
                       "expected_value": 0.50}.items():
        await alex.remember({"concept": concept, "mastery": m}, kind="mastery", idem=f"kg-{concept}")
    # FschoolAI 侧：只给课程概念表（curriculum，public.course_content），不给 mastery
    cc = await alex.bus.invoke("fschool", "get_course_concepts",
                               {"person_id": "uuid-alex", "course": "STATS110"})
    concepts = cc.get("course_concepts", [])
    # 脑侧：用自己的 mastery 比 FschoolAI 的概念表，挑最关键的缺口
    mastery = {m.body["concept"]: m.body["mastery"]
               for m in await alex.recall(kind="mastery", reinforce_on_recall=False) if "concept" in m.body}
    assessed = {c: mastery[c] for c in concepts if c in mastery}
    critical = min(assessed.items(), key=lambda kv: kv[1]) if assessed else ("?", 0)
    m = await alex.remember({"lesson_for": critical[0], "mastery": critical[1], "style": "visual"},
                            kind="lesson", idem="t06")
    lessons = await alex.recall(kind="lesson", reinforce_on_recall=False)
    ok = (cc.get("ok") and concepts and critical[0] == "central_limit_theorem"
          and any(r.id == m.id for r in lessons))
    print(f"   概念表 FschoolAI({len(concepts)} 个) ∩ 脑 mastery → 关键缺口={critical[0]}"
          f"(mastery {critical[1]}) → lesson {'✓' if ok else '✗'}")
    return ok


async def traj_07(alex: Brain, priya: Brain, ben: Brain, room: Brain) -> bool:
    print("[07 群体课程] FschoolAI 给概念表 + 多用户：规划一节群体课写入 room，3 人皆可读")
    cc = await alex.bus.invoke("fschool", "get_course_concepts",
                               {"person_id": "uuid-alex", "course": "STATS110"})
    concept = "central_limit_theorem" if "central_limit_theorem" in cc.get("course_concepts", []) \
        else (cc.get("course_concepts") or ["central_limit_theorem"])[0]
    await room.remember({"text": f"群体课：{concept}", "layers": {"alex": "example-first",
                         "priya": "formula", "ben": "step-by-step"}}, kind="group_lesson", idem="t07")
    reads = [len(await b.recall(kind="group_lesson", reinforce_on_recall=False)) for b in (alex, priya, ben)]
    ok = cc.get("ok") and all(r >= 1 for r in reads)
    print(f"   群体课={concept}；alex/priya/ben 读到 = {reads} → {'✓' if ok else '✗'}")
    return ok


# =========================== Web5 组 08–10 ================================= #
async def traj_08(store: InMemoryStore, alex: Brain) -> bool:
    print("\n[08 DID 注册] 身份=新 subject；脑 →bus→ web5.register_did（外部服务 stub）→ 存 DID 记忆")
    newuser = Brain(store, "uuid-newuser")
    did = await alex.bus.invoke("web5", "register_did", {"person": "newuser"})
    await newuser.remember({"did": did.get("did"), "dwn": did.get("dwn")}, kind="identity", idem="t08")
    rows = await newuser.recall(kind="identity", reinforce_on_recall=False)
    ok = did.get("ok") and any(m.body.get("did") for m in rows)
    print(f"   DID={did.get('did')}（密码学在外部服务，非脑内核）→ {'✓' if ok else '✗'}")
    return ok


async def traj_09(alex: Brain) -> bool:
    print("[09 可验证脑凭证] recall 脑记录 → 本地派生 claim → bus→ web5.issue_credential（ZK/VC 外部 stub）")
    records = await alex.recall(limit=100, reinforce_on_recall=False)
    academic = [m for m in records if "domain:academic" in m.tags or m.kind in ("mastery", "reflection", "lesson")]
    claims = {"academic_records": len(academic),
              "statistical_reasoning_percentile": min(99, 50 + 5 * len(academic))}   # 派生（占位）
    vbc = await alex.bus.invoke("web5", "issue_credential", {"subject": "uuid-alex", "claims": claims})
    ok = vbc.get("ok") and vbc.get("claims", {}).get("academic_records") == len(academic)
    print(f"   claim 来自 {len(academic)} 条脑记录 → 凭证 {vbc.get('credential_id')} → {'✓' if ok else '✗'}")
    return ok


async def traj_10(alex: Brain) -> bool:
    print("[10 毕业迁移] recall 全部记忆=导出 → bus→ web5.migrate_brain（DWN/钱包外部 stub）")
    everything = await alex.recall(limit=1000, reinforce_on_recall=False)
    res = await alex.bus.invoke("web5", "migrate_brain", {"count": len(everything)})
    ok = res.get("ok") and res.get("migrated") == len(everything) and len(everything) > 0
    print(f"   导出 {len(everything)} 条记忆 → 迁移到 {res.get('wallet')} → {'✓' if ok else '✗'}")
    return ok


def main() -> int:
    store = InMemoryStore()
    alex = Brain(store, "uuid-alex", reads=[ROOM])
    priya = Brain(store, "uuid-priya", reads=[ROOM])
    ben = Brain(store, "uuid-ben", reads=[ROOM])
    room = Brain(store, ROOM, reads=["uuid-alex", "uuid-priya", "uuid-ben"])   # 自习室编排视图

    brain_token, fschool_token = secrets.token_urlsafe(16), secrets.token_urlsafe(16)
    srv = BrainA2AServer(alex, name="NeuroAGI Brain", token=brain_token)
    brain_url = srv.start()
    proc, fschool_base = start_node_agent(brain_url, fschool_token, brain_token)
    print(f"brain A2A: {brain_url} | fschool A2A: {fschool_base}")

    results: dict[str, bool] = {}
    try:
        async def run():
            # 总线：FschoolAI（真 A2A，带 bearer）+ web5（外部服务 stub，生产中是另一个 A2A agent）
            await alex.bus.register("fschool", kind="a2a", endpoint=fschool_base,
                                    manifest={"auth_token": fschool_token})
            await alex.bus.register("web5", kind="local", handler=web5_service,
                                    manifest={"note": "stub for external ION/DWN/VC/ZK services"})
            results["01 作业辅导"] = await traj_01(alex)
            results["02 主动干预"] = await traj_02(alex)
            results["03 图书馆共享"] = await traj_03(alex, ben)
            results["04 夜间反思"] = await traj_04(alex)
            results["05 自习室(多用户)"] = await traj_05(alex, priya, ben, room)
            results["06 课程生成"] = await traj_06(alex)
            results["07 群体课程"] = await traj_07(alex, priya, ben, room)
            results["08 DID注册(Web5)"] = await traj_08(store, alex)
            results["09 脑凭证(Web5)"] = await traj_09(alex)
            results["10 毕业迁移(Web5)"] = await traj_10(alex)
        asyncio.run(run())
    finally:
        srv.stop()
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()

    print("\n—— 迁移可行性汇总 ——")
    for name, ok in results.items():
        print(f"   {name:<18}: {'✓ PASS' if ok else '✗ FAIL'}")
    all_ok = all(results.values()) and len(results) == 10
    print("\n学业组 01–07：完整迁移到 v2+A2A（记忆/多用户/共享空间/总线技能，真实跨进程调用）。")
    print("Web5 组 08–10：脑侧数据流迁移（身份=subject、claim=recall+派生、迁移=导出记忆）；")
    print("            加密/DID/DWN/VC/ZK 是总线上的【外部 A2A 服务】，本例用 stub 代替，刻意不进脑内核。")
    print(f"\n{'✓ 全部 10 个 trajectory 可迁移' if all_ok else '✗ 有场景失败'}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
