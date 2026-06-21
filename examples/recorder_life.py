"""
录音笔 · brain 生态闭环  ——  ASR 每小时同步 → 听懂归档 → 派发生态 agent → 主动触发

这是「录音笔接入 brain 生态」的逼真模拟，回答“生态 agent 怎么接入比较好”：

  生态 agent = 总线上的一个能力 + 一张 skill 卡片(manifest)。
  manifest 里的 description / when_to_use / actions 就是“技能说明书”——triage 读它来路由。
  注册一次(local/http/mcp 皆可)，brain 的 triage 用 list_capabilities + dispatch 选谁来干。
  双向：生态 agent 既被派活(dispatch)，也能把结果 ingest 回脑。

流程（全程 host 只做 ingest + 每小时 tick）：
  录音笔每小时把这一小时的 ASR(多人、嘈杂、错字)同步进来 → ingest 成 inbox →
  tick 上 triage 听懂它(挑出承诺/计划/意图/情绪，丢掉环境噪声) → 命中生态意图就 dispatch
  (想看演出→大麦订票并主动排观演提醒；网球反手点评→网球AI；孩子数学滑坡→fschoolAI) →
  每夜 sleep 把当天对话归档成 digest → 到点 scheduler 主动触发提醒任务。

    python examples/recorder_life.py            # 脚本化：确定性、零网络
    python examples/recorder_life.py --real     # 真 LLM：真正“听懂”任意 ASR
    python examples/recorder_life.py --scenario x.txt
"""
from __future__ import annotations

import json
import sys
import threading

from _agentbrain import DAY, NOW, banner  # sets sys.path

from closed_loop import parse_scenario  # reuse the txt parser

from brain import Brain, InMemoryStore  # noqa: E402

from integrations.pyagent import (  # noqa: E402
    AsyncBridge,
    build_triage_agent,
    install_reflection,
    install_scheduler,
    install_triage_watcher,
    load_llm,
    register_sleep_capability,
    schedule,
    set_focus,
)

HOUR = 3600.0
DEFAULT_SCENARIO = __file__.rsplit("/", 1)[0] + "/recorder_scenario.txt"


def hhmm(tm: str) -> float:
    if ":" not in tm:
        return 9 * HOUR
    h, m = tm.split(":")
    return int(h) * HOUR + int(m) * 60


# =========================================================================== #
#  生态 agent（skill 卡片 manifest + 处理器）—— 真实世界里这些是外部系统(http/mcp)，
#  这里用进程内 mock，但注册方式与真外部完全一致：brain.bus.register(name, manifest, ...)
#  处理器在 bus 协程里执行(同一事件循环)，所以内部用 await 直接操作脑，不走 bridge。
# =========================================================================== #
def register_ecosystem(brain, bridge, *, subject, clk):
    DAY_S = DAY

    async def _ingest(text, source, tags, kind="observation", salience=0.7):
        await brain.bus.ingest({"subject": subject, "kind": kind, "source": source,
                                "salience": salience, "tags": tags, "body": {"text": text}})

    async def _stamp_latest():  # stamp newest memory to sim time
        pass

    # —— 大麦网购票（幂等：同一场演出不重复下单/不重复排提醒）——
    async def damai(action, args):
        q = args.get("query", "演出")
        if action == "search":
            # 真实外部 agent 应当幂等：若已有未触发的观演提醒，说明这场已订，跳过重复
            scheds = await brain.recall(kind="schedule", limit=50,
                                        reinforce_on_recall=False, t=clk())
            if any(s.body.get("cap") == "remind" and not s.body.get("fired") for s in scheds):
                return {"ok": True, "already_booked": True,
                        "note": "这场演出此前已锁定，未重复下单"}
            found = "《狮子王》音乐剧 周六19:30 ¥380起（楼座尚有票）"
            await _ingest(f"大麦：为「{q}」找到 {found}，已为你锁定2张待确认", "damai",
                          ["external:damai", "plan:演出", "dim:家庭"])
            # 主动：在观演日早上排一个提醒任务（一次性 schedule，到点 scheduler 自触发）
            day_start = clk() - (clk() - NOW) % DAY_S
            show_morning = day_start + 2 * DAY_S + 9 * HOUR
            sbody = {"cap": "remind", "action": "run",
                     "args": {"text": "提醒：今天有演出（周六 19:30 狮子王），出门别忘了带票～"},
                     "at": show_morning, "every": None, "last_run": clk(), "fired": False}
            sm = await brain.remember(sbody, kind="schedule", salience=0.95,
                                      source="damai", tags=["schedule", "cap:remind"])
            sm.happened_at = sm.created_at = sm.last_seen_at = clk()
            await brain.store.update(sm)
            return {"ok": True, "found": found, "reminder_set": True}
        return {"ok": False, "error": f"damai 不支持 {action}"}

    # —— 网球课 AI 教练 ——
    async def tennis(action, args):
        note = args.get("note", "")
        if action == "log_feedback":
            await _ingest(f"网球课：教练点评——{note}；已加入训练重点，下次课练反手", "tennis",
                          ["external:tennis", "dim:健康", "training:反手"])
            return {"ok": True, "logged": note, "next_drill": "反手引拍+重心"}
        return {"ok": False, "error": f"tennis 不支持 {action}"}

    # —— FschoolAI 学业系统 ——
    async def fschool(action, args):
        issue = args.get("issue", "")
        if action == "plan":
            plan = "数学提升计划：每天 20min 错题复盘，本周重攻大题限时训练；周五跟进"
            await _ingest(f"FschoolAI：针对「{issue}」生成 {plan}", "fschool",
                          ["external:fschool", "dim:目标进展", "dim:家庭"])
            return {"ok": True, "plan": plan}
        return {"ok": False, "error": f"fschool 不支持 {action}"}

    # —— 主动提醒能力（被 scheduler 到点触发）——
    async def remind(action, args):
        await _ingest(args.get("text", "提醒"), "remind",
                      ["intervention", "reminder"], kind="intervention", salience=0.8)
        return {"ok": True}

    AGENTS = [
        ("damai", damai, {
            "description": "大麦网购票 agent",
            "when_to_use": "用户提到想看演出/演唱会/音乐剧/话剧/球赛/电影，想买票/订票/抢票时",
            "actions": {"search": {"args": {"query": "想看的演出/赛事"}}}}),
        ("tennis", tennis, {
            "description": "网球课 AI 教练",
            "when_to_use": "涉及网球技术动作(反手/正手/发球/握拍)、教练点评、约课/训练计划时",
            "actions": {"log_feedback": {"args": {"note": "教练点评/技术要点"}}}}),
        ("fschool", fschool, {
            "description": "FschoolAI 学业系统",
            "when_to_use": "出现明确的学习困难/成绩下滑/考试失利/厌学等需要干预的【问题】时;"
                           "日常的‘写作业/把作业写完/交作业’这类例行提醒不算问题，不要触发",
            "actions": {"plan": {"args": {"issue": "具体的学习问题"}}}}),
        ("remind", remind, {
            "description": "到点主动提醒（内部，由心跳/计划表触发）", "internal": True,
            "actions": {"run": {"args": {"text": "提醒内容"}}}}),
    ]
    for name, handler, manifest in AGENTS:
        bridge.run(brain.bus.register(name, kind="local", handler=handler, manifest=manifest))
    return [a[0] for a in AGENTS]


# =========================================================================== #
#  ASR-aware 感知提示（真 LLM 模式）
# =========================================================================== #
ASR_TRIAGE_PROMPT = (
    "你是个人 brain 的感知层。输入是录音笔某一小时的【原始 ASR】：多说话人、无标点、"
    "有谐音错字、夹杂环境噪声/听不清/跑题，多数时段其实没有有效信息。\n"
    "对每小时：\n"
    "1) 若基本是环境音/噪声/无意义闲聊，就【不要记】，直接说明略过。\n"
    "2) 否则【听懂它】：抽出真正要紧的东西——承诺/计划/意图/事实/人物/情绪，"
    "用 remember 记一条**提炼后的简短笔记**(不要存原始转写)，打 emotion:<negative/positive/neutral> "
    "和 dim:<关注维度> 标签。\n"
    "3) 若某个意图命中已注册的生态 agent，就 dispatch 给它(先 list_capabilities 看有谁)：\n"
    "   想看演出/买票 → damai.search {query}; 网球技术/教练点评 → tennis.log_feedback {note}; "
    "孩子或自己【确有学习困难/成绩问题】→ fschool.plan {issue}。\n"
    "   注意：‘把作业写完/周五前交作业’这类例行催促不是学习困难，别派 fschool；"
    "派发前看 when_to_use，不确定就只记不派。\n"
    "可以同时 remember 和 dispatch(多个)。\n"
    "4) 【查重去重】别人只是又提了一句、或同一件事反复出现(如多次聊到同一场演出)，"
    "不要重复记录、更不要重复派发同一个任务——只在出现【新】的意图/信息时才 dispatch。\n"
    "简洁，用工具行动。"
)


# =========================================================================== #
#  脚本化 ASR LLM（确定性、零网络；--real 时换真模型）
# =========================================================================== #
NOISE = ["噪声", "听不清", "无对话", "基本噪声", "几乎无对话", "无关闲聊", "请勿", "下一站", "挤死"]
NEG = ["不想上学", "听不懂", "笨", "马虎"]
POS = ["太好啦", "好耶", "期待", "震撼", "太棒"]
# 脚本化路由用“明确意图词”而非泛词，避免误派(真 LLM 模式靠理解，不用这张表)。
ROUTES = [  # (关键词, cap, action, arg_key)
    (("订票", "抢票", "买票", "购票"), "damai", "search", "query"),
    (("反手", "正手", "发球", "握拍", "引拍", "教练"), "tennis", "log_feedback", "note"),
    (("月考", "成绩", "听不懂", "不及格", "滑坡"), "fschool", "plan", "issue"),
]
DIMS = [(("孩子", "闺女", "女孩", "男孩", "上学", "早餐", "晚饭", "作业", "月考"), "家庭"),
        (("网球", "反手", "跑", "球"), "健康"),
        (("月考", "数学", "复习", "成绩"), "目标进展")]


class RecorderScriptedLLM:
    model = "scripted-asr"

    def __init__(self):
        self._n = 0
        self._lock = threading.Lock()

    def _id(self):
        with self._lock:
            self._n += 1
            return f"r{self._n}"

    def _multi(self, calls):
        oa = [{"id": c["id"], "type": "function",
               "function": {"name": c["name"], "arguments": c["arguments"]}} for c in calls]
        return {"assistant_message": {"role": "assistant", "content": None, "tool_calls": oa},
                "content": None, "tool_calls": calls, "finish_reason": "tool_calls",
                "usage": None, "timing": {"duration_first_token": 0.0, "duration_total": 0.0}}

    def _final(self, text):
        return {"assistant_message": {"role": "assistant", "content": text}, "content": text,
                "tool_calls": [], "finish_reason": "stop", "usage": None,
                "timing": {"duration_first_token": 0.0, "duration_total": 0.0}}

    def _call(self, name, args):
        return {"id": self._id(), "name": name, "arguments": json.dumps(args, ensure_ascii=False)}

    def stream_chat(self, messages, tools=None, **kw):
        system = messages[0]["content"]
        user = next((m["content"] for m in messages if m["role"] == "user"), "")
        turns = sum(1 for m in messages if m.get("role") == "tool")

        if "感知层" in system or "TRIAGE" in system:          # ASR triage
            if turns:
                return self._final("已处理本小时。")
            has_route = any(any(k in user for k in kws) for kws, *_ in ROUTES)
            is_noise = any(k in user for k in NOISE) and not has_route \
                and not any(k in user for k in NEG + POS)
            if is_noise:
                return self._final("本小时基本是环境噪声，略过。")
            emo = "negative" if any(k in user for k in NEG) else (
                "positive" if any(k in user for k in POS) else "neutral")
            tags = [f"emotion:{emo}"]
            for kws, dim in DIMS:
                if any(k in user for k in kws):
                    tags.append(f"dim:{dim}")
            tags = sorted(set(tags))
            summary = user[:60].replace("\n", " ")
            calls = [self._call("remember", {"text": f"[录音] {summary}…", "kind": "observation",
                                             "salience": 0.6, "tags": tags})]
            for kws, cap, action, ak in ROUTES:
                if any(k in user for k in kws):
                    calls.append(self._call("dispatch", {"capability": cap, "action": action,
                                                         "args": {ak: summary}}))
            return self._multi(calls)

        if "digest" in system or "consolidate" in system.lower():
            lines = [ln[2:].strip() for ln in user.splitlines() if ln.startswith("- ")]
            return self._final("本日纪要：" + "；".join(lines) if lines else "本日无要点。")

        if "caring companion" in system:
            if turns:
                return self._final("已记下关心。")
            return self._call_final_support()
        return self._final("ok")

    def _call_final_support(self):
        return self._multi([self._call("remember", {
            "text": "家里这几天气压有点低，记得多陪陪孩子，别给太大压力。",
            "kind": "intervention", "salience": 0.6, "tags": ["intervention", "emotion:support"]})])


# =========================================================================== #
def main():
    real = "--real" in sys.argv
    scenario = DEFAULT_SCENARIO
    if "--scenario" in sys.argv:
        scenario = sys.argv[sys.argv.index("--scenario") + 1]
    subject, foci, schedules, events = parse_scenario(scenario)

    llm = load_llm() if real else RecorderScriptedLLM()
    bridge = AsyncBridge()
    brain = Brain(InMemoryStore(), subject=subject)
    clock = {"t": NOW}

    def clk():
        return clock["t"]

    banner(f"录音笔 · {subject} · {'真 LLM' if real else '脚本化 LLM'} · 数据 {scenario.rsplit('/', 1)[-1]}")
    print("host 只做：每小时把 ASR ingest 进来 + tick；听懂/归档/派发/提醒都是 brain 的 watcher 自驱。\n")

    for dim in foci:
        set_focus(brain, bridge, dim, clock=clk)
    eco = register_ecosystem(brain, bridge, subject=subject, clk=clk)
    print(f"关注维度：{foci}")
    print(f"已注册生态 agent（skill 卡片）：{eco}")
    register_sleep_capability(brain, bridge, llm, subject=subject, foci=foci, window=DAY, clock=clk)

    triage = build_triage_agent(brain, bridge, llm, subject=subject, clock=clk,
                                system_prompt=ASR_TRIAGE_PROMPT)
    install_triage_watcher(brain, bridge, triage, clock=clk)
    install_scheduler(brain, bridge, clock=clk)   # 统一驱动：日级 sleep + 动态 at 提醒
    install_reflection(brain, bridge, llm, subject=subject, foci=foci, streak=3, clock=clk)
    # 日级“睡眠整理”作为一条计划表：首触发在 D1 23:30，之后每天一次（at + every）。
    schedule(brain, bridge, "sleep", at=NOW + 23 * HOUR + 30 * 60, every=DAY, clock=clk)

    def all_mem():
        return bridge.run(brain.recall(limit=400, reinforce_on_recall=False, t=clk()))

    ECO_SRC = {"damai", "tennis", "fschool", "remind"}
    days = sorted(events)
    for d in days:
        for tm, src, text in sorted(events[d], key=lambda e: hhmm(e[0])):
            clock["t"] = NOW + (d - 1) * DAY + hhmm(tm)
            ids_before = {m.id for m in all_mem()}
            bridge.run(brain.bus.ingest({"subject": subject, "kind": "inbox", "source": src,
                                         "salience": 0.5, "body": {"text": text, "at": tm}}))
            bridge.run(brain.tick())
            new = [m for m in all_mem() if m.id not in ids_before and m.kind not in ("inbox", "schedule")]
            print(f"D{d} {tm} ⟵ {src}: {text[:46]}…")
            for m in new:
                flag = "  ↳📤生态" if m.source in ECO_SRC else "  ↳🧠归档"
                body = m.body.get("text") or str(m.body)
                print(f"      {flag} [{m.kind}] src={m.source} :: {body[:70]}")
        # 夜间脉搏：host 只是再 tick 一次；scheduler 自己看到 sleep 到点→归档(brain 自驱)
        clock["t"] = NOW + (d - 1) * DAY + 23 * HOUR + 30 * 60
        ids_before = {m.id for m in all_mem()}
        bridge.run(brain.tick())
        new = [m for m in all_mem() if m.id not in ids_before and m.kind == "digest"]
        for m in new:
            print(f"D{d} 🌙 夜间归档 digest :: {(m.body.get('text') or '')[:90]}")

    banner(f"结束 · {subject} 脑中沉淀")
    rows = all_mem()
    for kind in ["focus", "schedule", "digest", "fact", "todo", "observation", "intervention"]:
        items = [m for m in rows if m.kind == kind]
        if not items:
            continue
        print(f"\n[{kind}] ({len(items)})")
        for m in sorted(items, key=lambda x: x.happened_at):
            txt = (f"cap={m.body.get('cap')}" if kind == "schedule" else m.body.get("text", m.body))
            print(f"   src={m.source:8} :: {str(txt)[:80]}")
    allm = bridge.run(brain.store.query(subject, include_forgotten=True, limit=999))
    print(f"\n累计写入 {len(allm)}，活跃 {len(rows)}。")
    print("闭环：ASR每小时 ingest → triage 听懂(噪声丢弃) → 命中即 dispatch 生态 agent → "
          "结果 ingest 回脑 → 每夜归档 → 到点主动提醒。生态 agent = 总线能力 + skill 卡片，"
          "注册一次即可被路由；host 全程只 ingest + tick。")
    bridge.close()


if __name__ == "__main__":
    main()
