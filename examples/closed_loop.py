"""
闭环 · 谁调度 / 谁触发 / 如何闭环  —— 数据外置版

所有剧情/数据在 examples/closed_loop_scenario.txt（可随意改）；本文件只剩“引擎”：
解析场景 → 跑闭环。对照 sim_life.py（harness 亲自导演），这里 harness **只做两件事**：
把外部事件 `ingest` 进来、按节拍调 `tick`。其余全是 brain 的 watcher 在 tick 上自驱：

    感知(triage 吃 inbox) → 调度(scheduler 到点跑 sleep) → 反思(低落连击→主动关心)

闭环：ingest 写记忆 → tick 的 watcher 读记忆、invoke agent → agent 把结果 ingest 回来 →
成新记忆 → 下一拍再被读。多来源（user/fschool/health/friend…）走的是同一条 ingest 路。

    python examples/closed_loop.py                 # 脚本化 LLM：确定性、零网络（关键词分类，够看流程）
    python examples/closed_loop.py --real          # 真 LLM（走 config.yaml）：真实理解任意文本
    python examples/closed_loop.py --days 7         # 只跑前 7 天
    python examples/closed_loop.py --scenario x.txt # 换一份场景数据
"""
from __future__ import annotations

import sys

from _agentbrain import DAY, NOW, banner  # sets sys.path

from sim_life import FOCI as _DEFAULT_FOCI, ScriptedLLM  # noqa: E402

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

DEFAULT_SCENARIO = __file__.rsplit("/", 1)[0] + "/closed_loop_scenario.txt"


# --------------------------------------------------------------------------- #
# 解析场景 txt：返回 (subject, foci, schedules, events_by_day)
# --------------------------------------------------------------------------- #
def parse_scenario(path: str):
    subject = "owner"
    foci: list[str] = []
    schedules: list[dict] = []
    events: dict[int, list[tuple[str, str]]] = {}
    with open(path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("@subject"):
                subject = line.split(None, 1)[1].strip()
            elif line.startswith("@focus"):
                foci.append(line.split(None, 1)[1].strip())
            elif line.startswith("@schedule"):
                parts = line.split()
                cap = parts[1]
                kv = dict(p.split("=", 1) for p in parts[2:] if "=" in p)
                schedules.append({"cap": cap,
                                  "every": float(kv["every"]) * DAY if "every" in kv else None,
                                  "at": float(kv["at"]) if "at" in kv else None})
            elif line[0] == "D" and "|" in line:
                head, src, text = (x.strip() for x in line.split("|", 2))
                hp = head.split()                 # "D5 23:40" -> ["D5", "23:40"]
                day = int(hp[0][1:])
                tm = hp[1] if len(hp) > 1 else ""
                events.setdefault(day, []).append((tm, src, text))
    return subject, foci, schedules, events


def main() -> None:
    real = "--real" in sys.argv
    scenario = DEFAULT_SCENARIO
    if "--scenario" in sys.argv:
        scenario = sys.argv[sys.argv.index("--scenario") + 1]
    subject, foci, schedules, events = parse_scenario(scenario)
    foci = foci or _DEFAULT_FOCI
    last_day = max(events) if events else 0
    days = last_day
    if "--days" in sys.argv:
        days = min(int(sys.argv[sys.argv.index("--days") + 1]), last_day)

    llm = load_llm() if real else ScriptedLLM(foci)
    bridge = AsyncBridge()
    brain = Brain(InMemoryStore(), subject=subject)
    clock = {"t": NOW}

    def clk():
        return clock["t"]

    banner(f"闭环 · {subject} · {days} 天 · {'真 LLM' if real else '脚本化 LLM'} · 数据来自 "
           f"{scenario.rsplit('/', 1)[-1]}")
    print("host 全程只做两件事：ingest(外部事件) + tick(节拍)；其余都是 brain 的 watcher 自驱。")

    # —— 一次性配置：全是记忆/能力 —— #
    for dim in foci:
        set_focus(brain, bridge, dim, clock=clk)
    register_sleep_capability(brain, bridge, llm, subject=subject, foci=foci,
                              window=DAY, clock=clk)
    print(f"关注维度：{foci}")

    # —— 把“认知”装成 watcher，注册顺序即 tick 内执行顺序：感知 → 调度 → 反思 —— #
    triage = build_triage_agent(brain, bridge, llm, subject=subject, clock=clk)
    install_triage_watcher(brain, bridge, triage, clock=clk)
    install_scheduler(brain, bridge, clock=clk)
    install_reflection(brain, bridge, llm, subject=subject, foci=foci, streak=3, clock=clk)

    for sc in schedules:
        schedule(brain, bridge, sc["cap"], every=sc["every"], at=sc["at"], clock=clk)
        print(f"计划表：cap={sc['cap']} every={(sc['every'] or 0) / DAY:g}天")

    def recall_all():
        return bridge.run(brain.recall(limit=300, reinforce_on_recall=False, t=clk()))

    def latest(kind):
        items = [m for m in recall_all() if m.kind == kind]
        return max(items, key=lambda m: m.happened_at) if items else None

    # ============================ 每日闭环 ============================ #
    for d in range(1, days + 1):
        clock["t"] = NOW + d * DAY
        evs = events.get(d, [])
        n_iv_before = len([m for m in recall_all() if m.kind == "intervention"])

        # ———— host 本拍：① ingest 外部事件(原始流) ② tick ————
        for tm, src, text in evs:
            bridge.run(brain.bus.ingest({"subject": subject, "kind": "inbox",
                                         "source": src, "salience": 0.5,
                                         "body": {"text": text, "at": tm}}))
        res = bridge.run(brain.tick())     # ← brain 自驱：感知→调度(sleep)→反思
        # ——————————————————————————————————————————————

        rows = recall_all()
        n_iv_after = len([m for m in rows if m.kind == "intervention"])
        fired = n_iv_after > n_iv_before
        dig = latest("digest")

        print(f"\n━━━━━━━━ 第 {d} 天 ━━━━━━━━")
        print(f"  📥 host ingest {len(evs)} 条原始片段：")
        for tm, src, text in evs:
            print(f"        ⟵ {tm:5} {src:8} 「{text}」")
        print(f"  ⚙️  host tick() → brain 自驱：")
        if dig:
            print(f"        · 感知+调度：当天压成 digest「{dig.body.get('text')}」")
            print(f"                     tags={dig.tags} salience={dig.salience:.2f}")
        if fired:
            iv = latest("intervention")
            print(f"        · 反思：💬 检测到连续低落，主动送出关心「{iv.body.get('text')}」")
        else:
            print(f"        · 反思：—（未达触发阈值）")
        print(f"        · 遗忘 {res['forgotten']} 条；当前活跃 {len(rows)} 条")

    # ============================ 终局画像 ============================ #
    banner(f"{days} 天后 · {subject} 脑中沉淀（全程 host 只 ingest+tick，以下皆 brain 自驱产出）")
    rows = recall_all()
    for kind in ["focus", "schedule", "digest", "intervention", "fact", "todo", "observation"]:
        items = [m for m in rows if m.kind == kind]
        if not items:
            continue
        print(f"\n[{kind}] ({len(items)})")
        for m in sorted(items, key=lambda x: x.happened_at):
            if kind == "schedule":
                txt = f"cap={m.body.get('cap')} every={(m.body.get('every') or 0) / DAY:g}天"
            else:
                txt = m.body.get("text", m.body)
            emo = next((t.split(":")[1] for t in m.tags if t.startswith("emotion:")), "")
            emo = f" 情绪={emo}" if emo else ""
            print(f"   src={m.source:9}{emo} :: {txt}")

    allmem = bridge.run(brain.store.query(subject, include_forgotten=True, limit=999))
    n_forgotten = sum(1 for m in allmem if m.forgotten_at is not None)
    print(f"\n累计写入 {len(allmem)} 条，其中 {n_forgotten} 条已遗忘（睡眠整理吸收 + 自然衰减），活跃 {len(rows)} 条。")
    print("\n闭环要点：")
    print("  · 多来源外部信号(user/fschool/health/friend/calendar…) 走同一条 ingest→tick→triage 路；")
    print("  · sleep 由 scheduler 读「计划表」到点自调，不是 harness 点名；")
    print("  · 连续低落由 reflection watcher 自己发现→invoke support→结果 ingest 回脑（闭环）；")
    print("  · host 全程只有 ingest + tick；生产形态 = brain/server.py 的后台心跳。")
    bridge.close()


if __name__ == "__main__":
    main()
