"""
真实生活仿真 · 一个人 N 天，信息不断流入 → 归档 → 每夜睡眠整理 → 主动干预

把四件事串成一条真实的生活线（全部是加法，内核零改动）：
  · 点3 关注选项：用户 opt-in 一组 focus 维度（情绪/健康/目标），triage 据此 steer 归档
  · 点5 N 天流入：每天若干自然语言事件流入，triage 实时归档（filed in 逻辑时间）
  · 点4 睡眠整理：每夜把当天原始记录压成 1 条 digest、遗忘被吸收的原始条目、按衰减重算
  · 点1 主动干预：连续低落达到阈值时，脑在心跳上主动调 support agent 关心你（没人提问）

两种模式：
    python examples/sim_life.py           # 脚本化 LLM：确定性、零网络、可重复
    python examples/sim_life.py --real    # 真 LLM（走 config.yaml）：看真实归档/摘要/关心
    python examples/sim_life.py --days 4  # 只跑前 4 天
"""
from __future__ import annotations

import sys
import threading

from _agentbrain import DAY, NOW, banner, hr  # sets sys.path

from integrations.pyagent import (  # noqa: E402
    AsyncBridge,
    build_triage_agent,
    install_reflection,
    load_llm,
    set_focus,
    sleep_consolidate,
)
from brain import Brain, InMemoryStore  # noqa: E402

FOCI = ["情绪", "健康", "目标进展"]

# 一个人 6 天的自然语言流：第 2–4 天是一段低潮（触发主动关心），第 5–6 天回暖；
# 夹杂与关注无关的琐事（牛肉面 / 刷手机）以演示它们被压缩/淡出。
DAYS = [
    ["今天开始准备期末复习，给自己定了个目标。", "晚上去跑了 3 公里，挺爽的。", "中午随便吃了碗牛肉面。"],
    ["复习数学一直走神，有点焦虑。", "晚上没睡好，失眠到很晚。"],
    ["今天压力很大，作业堆积，很烦。", "又没去跑步，感觉自己有点颓。"],
    ["还是提不起劲，有点难过。", "下午刷了好久手机。"],
    ["和朋友聊了聊，心情好多了。", "重新开始跑步，状态回来了。"],
    ["复习进度追上来了，对期末有信心了。", "早睡了，第二天精神不错。"],
]


# --------------------------------------------------------------------------- #
# 脚本化 LLM：一个确定性、线程安全的 stream_chat 替身（无网络）。
# 它不"聪明"，只是用透明的关键词规则把流程确定性地跑通；--real 时换成真模型。
# --------------------------------------------------------------------------- #
# 关键词表（脚本化分类器用；真 LLM 模式不需要，它直接理解文本）。
# 为应对更原始/口语化的碎片，词表覆盖行为与情绪线索，而非只认完整句子。
# 注意：脚本化关键词无法理解否定/语境（如“没那么钻牛角尖”其实是好转），
# 所以只收无歧义的负面词；语义判断交给真 LLM 模式。
NEG = ["焦虑", "难过", "压力", "烦", "累", "颓", "失眠", "提不起劲", "没睡好", "堆积",
       "摆烂", "难受", "丧", "太菜", "走神", "懒得"]
POS = ["开心", "爽", "信心", "好多了", "状态回来", "精神", "满足", "放松",
       "搞懂", "懂了", "清醒", "舒服", "有底", "追上", "总算", "顺"]
DIM_RULES = [
    (("跑", "运动", "健身", "睡", "锻炼", "手环", "心率", "步数", "配速", "深睡"), "健康"),
    (("复习", "项目", "论文", "面试", "学习", "目标", "进度", "作业", "备考",
      "ds", "线代", "特征值", "二次型", "期中", "答疑", "成绩"), "目标进展"),
    (("朋友", "家人", "妈妈", "同事", "聚", "老王", "室友", "撸串", "聊"), "人际关系"),
    (("书", "吉他", "画", "电影", "游戏"), "兴趣爱好"),
]
TODO_KW = ["记得", "截止", "deadline", "提交", "要交", "别忘"]


class ScriptedLLM:
    model = "scripted"

    def __init__(self, foci: list[str]) -> None:
        self.foci = foci
        self._n = 0
        self._lock = threading.Lock()

    def _id(self) -> str:
        with self._lock:
            self._n += 1
            return f"c{self._n}"

    def _call(self, name, args):
        import json
        cid = self._id()
        return {
            "assistant_message": {"role": "assistant", "content": None,
                                  "tool_calls": [{"id": cid, "type": "function",
                                                  "function": {"name": name,
                                                               "arguments": json.dumps(args, ensure_ascii=False)}}]},
            "content": None,
            "tool_calls": [{"id": cid, "name": name, "arguments": json.dumps(args, ensure_ascii=False)}],
            "finish_reason": "tool_calls", "usage": None,
            "timing": {"duration_first_token": 0.0, "duration_total": 0.0},
        }

    def _final(self, text):
        return {"assistant_message": {"role": "assistant", "content": text},
                "content": text, "tool_calls": [], "finish_reason": "stop",
                "usage": None, "timing": {"duration_first_token": 0.0, "duration_total": 0.0}}

    def _classify(self, text):
        tags = []
        emo = "negative" if any(k in text for k in NEG) else (
            "positive" if any(k in text for k in POS) else None)
        if emo:
            tags += [f"emotion:{emo}", "dim:情绪"]
        for kws, dim in DIM_RULES:
            if any(k in text for k in kws):
                tags.append(f"dim:{dim}")
        tags = sorted(set(tags))
        kind = "todo" if any(k in text for k in TODO_KW) else "observation"
        dims = [t[4:] for t in tags if t.startswith("dim:")]
        on_focus = any(d in self.foci for d in dims)
        sal = 0.55 if on_focus else 0.25
        if emo == "negative":
            sal = min(0.7, sal + 0.1)
        if kind == "todo":
            sal = 0.7
        return kind, sal, tags

    def stream_chat(self, messages, tools=None, **kw):
        system = messages[0]["content"]
        user = next((m["content"] for m in messages if m["role"] == "user"), "")
        tool_turns = sum(1 for m in messages if m.get("role") == "tool")

        if "TRIAGE" in system:
            if tool_turns == 0:
                kind, sal, tags = self._classify(user)
                return self._call("remember", {"text": user, "kind": kind,
                                               "salience": sal, "tags": tags})
            return self._final("已归档。")

        if "digest" in system or "consolidate" in system.lower():
            lines = [ln[2:].strip() for ln in user.splitlines() if ln.startswith("- ")]
            return self._final("本日小结：" + "；".join(lines) if lines else "本日无要点。")

        if "caring companion" in system:
            if tool_turns == 0:
                return self._call("remember", {
                    "text": "看到你这几天有点低落，先别太苛责自己；今晚早点休息，明天挑一件最小的事做起来就好。",
                    "kind": "intervention", "salience": 0.6,
                    "tags": ["intervention", "emotion:support"]})
            return self._final("已送上一句关心并记下。")

        return self._final("ok")


# --------------------------------------------------------------------------- #
def run(real: bool, days: int) -> None:
    llm = load_llm() if real else ScriptedLLM(FOCI)
    bridge = AsyncBridge()
    brain = Brain(InMemoryStore(), subject="vincent")
    clock = {"t": NOW}

    def clk():
        return clock["t"]

    banner(f"真实生活仿真 · vincent · {days} 天 · {'真 LLM' if real else '脚本化 LLM'}")

    # 点3：用户选择想被关注的维度（focus 只是一条 kind='focus' 的记忆）
    for dim in FOCI:
        set_focus(brain, bridge, dim, clock=clk)
    print(f"用户已 opt-in 关注：{FOCI}（triage 会据此 steer 归档）")

    # 点1+4：装上"反思"watcher（情绪连续低落→主动调 support agent）
    install_reflection(brain, bridge, llm, subject="vincent", foci=FOCI, streak=3, clock=clk)

    triage = build_triage_agent(brain, bridge, llm, subject="vincent", clock=clk)

    for d in range(1, days + 1):
        clock["t"] = NOW + d * DAY
        print(f"\n———————— 第 {d} 天 ————————")
        for ev in DAYS[d - 1]:
            print(f"  🧑 {ev}")
            triage.run(ev)
        # 夜：睡眠整理（压缩/合并/遗忘/重算）+ 心跳（可能触发主动关心）
        rep = sleep_consolidate(brain, bridge, llm, subject="vincent",
                                t=clk(), since=clk() - DAY, foci=FOCI)
        before = bridge.run(brain.recall(limit=200, reinforce_on_recall=False, t=clk()))
        bridge.run(brain.tick())
        after = bridge.run(brain.recall(limit=200, reinforce_on_recall=False, t=clk()))
        fired = [m for m in after if m.source == "support" and m not in before]
        print(f"  🌙 睡眠整理：{rep['absorbed']} 条原始记录→1 条 digest，自然遗忘 {rep['forgotten']} 条；"
              f"活跃记忆 {len(after)} 条" + ("　💬 脑主动送来一句关心" if fired else ""))

    # N 天后：沉淀下来的"画像"
    banner(f"{days} 天后 · vincent 脑中沉淀（原始流已被压成 digest，沿关注维度成形）")
    rows = bridge.run(brain.recall(limit=200, reinforce_on_recall=False, t=clk()))
    for kind in ["focus", "digest", "intervention", "fact", "todo", "observation", "note"]:
        items = [m for m in rows if m.kind == kind]
        if not items:
            continue
        print(f"\n[{kind}] ({len(items)})")
        for m in sorted(items, key=lambda x: x.happened_at):
            emo = next((t.split(":")[1] for t in m.tags if t.startswith("emotion:")), "")
            emo = f" 情绪={emo}" if emo else ""
            print(f"   sal={m.salience:.2f}{emo} :: {m.body.get('text')}")

    forgotten = bridge.run(brain.store.query("vincent", include_forgotten=True, limit=500))
    n_forgotten = sum(1 for m in forgotten if m.forgotten_at is not None)
    print(f"\n累计写入 {len(forgotten)} 条，其中 {n_forgotten} 条已被遗忘（睡眠整理吸收 + 自然衰减），"
          f"活跃 {len(rows)} 条。")
    print("要点：信息持续流入 → 实时归档 → 每夜压缩/合并/遗忘 → 低潮时主动关心；"
          "内核仍是 5 文件 2 表，全部能力都是加法。")
    bridge.close()


def main() -> None:
    real = "--real" in sys.argv
    days = len(DAYS)
    if "--days" in sys.argv:
        days = min(int(sys.argv[sys.argv.index("--days") + 1]), len(DAYS))
    run(real=real, days=days)


if __name__ == "__main__":
    main()
