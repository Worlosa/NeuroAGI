"""
classroom_video.py — 课堂视频 → 按学生(座位编号)的时序学习质量评估(零依赖)

上游是一台真实的外部"视觉设备":../../classroom_eye/extract.py 把教室固定
机位视频(纯 ffmpeg+numpy 像素统计,零模型)变成按座位编号的状态时序信号。
本文件是 brain 侧的消费端,演示四件事,全部用既有机制、内核零改动:

  1. 【结构化信号直接入脑】设备固件已经完成了"感知提炼"(它就是 perceiver,
     只是跑在设备上),信号是结构化观察而非原始噪声 —— 所以直接
     bus.ingest(kind="observation") 入各学生 scope,不再过 inbox/triage。
     inbox 管道留给原始流(ASR 转写那种);两条路都是信封约定的一部分。
  2. 【每学生一个 scope】subject="student:S07",多租户隔离天然成立;
     班级报告写 class scope,audience 给老师。
  3. 【证据累积,不是单帧定罪】cortex.HypothesisEngine 规则:
     attention:low 反复出现 → "课堂专注度持续偏低"假设,3 个低质量窗口
     才升格(= reflection streak 的泛化);单条低分窗口什么都不触发。
  4. 【介入过策略闸】给老师的关注名单是一条聚合通知,经 PolicyGate
     (重要性/预算/冷却)发出 —— 不为每个学生刷一条。

    python3 examples/classroom_video.py [signals.jsonl 路径]

本例"导演式"地按窗口推进时间并调用 engine.step()(和 sim_life 一样便于
叙事);生产形态是 closed_loop 那种 watcher 自驱,机制相同。
"""
from __future__ import annotations

import asyncio
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from brain import Brain, InMemoryStore  # noqa: E402

from cortex import HypothesisEngine, PolicyGate, file_memory  # noqa: E402

DEFAULT_SIGNALS = os.path.join(os.path.dirname(ROOT), "classroom_eye", "out",
                               "signals.jsonl")
T0 = 1_000_000_000.0                    # 课堂开始 ≙ 视频水印 16:00:00
LESSON = "class:fschool:lesson-1600"
GLYPH = {"focused": "█", "neutral": "▒", "restless": "✗", "still": "·"}
LOW_Q = 0.45                            # 低质量窗口 → attention:low 证据


def clock_of(t: float) -> str:
    s = int(t - T0)
    return f"16:{s // 60:02d}:{s % 60:02d}"


async def main() -> None:
    path = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_SIGNALS
    signals = [json.loads(line) for line in open(path)]
    students = sorted({s["student"] for s in signals})
    windows = sorted({(s["t_start"], s["t_end"]) for s in signals})
    print(f"信号源:{os.path.relpath(path, ROOT)}  "
          f"学生 {len(students)} 人 × 窗口 {len(windows)} 个(每 "
          f"{windows[0][1] - windows[0][0]:.0f}s)\n")

    store = InMemoryStore()
    clock = {"t": T0}
    clk = lambda: clock["t"]

    # 每学生一个 scope 视图 + 一个假设引擎(attention:low 连击 → 升格)
    brains = {sid: Brain(store, subject=f"student:{sid}") for sid in students}
    engines = {}
    for sid, b in brains.items():
        e = HypothesisEngine(b, clock=clk, gain=0.35, promote_at=0.7,
                             auto_cluster=False)
        e.rule("attention:low", "课堂专注度持续偏低，建议关注", dimension="课堂专注")
        engines[sid] = e

    teacher = Brain(store, subject=LESSON, reads=[f"student:{s}" for s in students])
    inbox: list[str] = []

    async def notify(action, args):
        inbox.append(args.get("text", ""))
        return {"ok": True}

    await teacher.bus.register("notify", kind="local", handler=notify,
                               manifest={"internal": True, "actions": {"send": {}}})
    gate = PolicyGate(teacher, quiet=None, daily_budget=3, min_importance=0.5,
                      cooldown=1800, clock=clk, day_anchor=T0)
    await gate.install()

    # —— 按时序回放:设备信号 ingest 入各学生 scope,证据逐窗累积 ———————— #
    by_window: dict[tuple, list[dict]] = {}
    for s in signals:
        by_window.setdefault((s["t_start"], s["t_end"]), []).append(s)

    promoted_at: dict[str, str] = {}
    for w in windows:
        clock["t"] = T0 + w[1]
        for sig in by_window[w]:
            sid = sig["student"]
            tags = ["modality:vision:attention", "device:classroom-cam-01",
                    f"state:{sig['state']}", "dim:课堂专注",
                    f"seat:r{sig['seat']['row']}c{sig['seat']['col']}"]
            if sig["quality"] < LOW_Q:
                tags.append("attention:low")
            elif sig["quality"] > 0.7:
                tags.append("attention:high")
            await teacher.bus.ingest({
                "subject": f"student:{sid}", "kind": "observation",
                "source": "classroom-cam-01", "tags": tags,
                "salience": 0.5,
                "idem": f"cam01-{sid}-{w[0]}",        # 设备重传安全
                "body": {"text": f"{clock_of(T0 + w[0])} {sig['state']}"
                                 f" q={sig['quality']}",
                         "quality": sig["quality"], "state": sig["state"],
                         "metrics": sig["metrics"],
                         "confidence": sig["confidence"],
                         "t_start": sig["t_start"], "t_end": sig["t_end"]},
            })
            m = (await brains[sid].recall(kind="observation", limit=1,
                                          reinforce_on_recall=False, t=clk()))[0]
            m.happened_at = m.created_at = m.last_seen_at = T0 + w[0]
            await store.update(m)
        for sid in students:                          # 证据累积(导演式 step)
            await engines[sid].step()
        for sid in students:
            if sid in promoted_at:
                continue
            hyps = await brains[sid].recall(kind="hypothesis", limit=5,
                                            reinforce_on_recall=False, t=clk())
            if any(h.body.get("status") == "promoted" for h in hyps):
                promoted_at[sid] = clock_of(clk())
                print(f"  💡 {clock_of(clk())}  {sid} 低质量窗口累计达阈 → "
                      f"升格「需要关注」假设(证据 ≥3,非单帧定罪)")

    # —— 课后报告:recall 之上的纯函数(派生层) ———————————————————— #
    per: dict[str, list] = {}
    for sid in students:
        rows = await brains[sid].recall(kind="observation", limit=100,
                                        reinforce_on_recall=False, t=clk())
        per[sid] = sorted(rows, key=lambda m: m.happened_at)

    def avg_q(sid):
        return sum(m.body["quality"] for m in per[sid]) / max(1, len(per[sid]))

    ranking = sorted(students, key=avg_q)
    watch = [s for s in ranking if s in promoted_at]

    lines = []
    lines.append(f"# 课堂学习质量报告 · {LESSON} · 16:00 起 {int(windows[-1][1])} 秒")
    lines.append("")
    lines.append(f"- 学生(按座位编号匿名):{len(students)} 人;"
                 f"窗口:{len(windows)} × {windows[0][1] - windows[0][0]:.0f}s;"
                 f"信号源:classroom_eye(零模型像素统计,confidence=0.55)")
    lines.append(f"- 时序图例:█ 专注(伏案书写) ▒ 中性 ✗ 烦躁(大幅动作) · 静止")
    lines.append("")
    lines.append("## 建议关注(假设已升格:低质量窗口证据 ≥3)")
    lines.append("")
    if watch:
        for sid in watch:
            seat = per[sid][0].tags
            seat = next((t[5:] for t in seat if t.startswith("seat:")), "?")
            strip = "".join(GLYPH[m.body["state"]] for m in per[sid])
            lines.append(f"- **{sid}**(座位 {seat})均分 {avg_q(sid):.2f}"
                         f" `{strip}` 升格于 {promoted_at[sid]}")
    else:
        lines.append("- (无)")
    lines.append("")
    lines.append("## 全员时序(按平均质量升序)")
    lines.append("")
    lines.append("| 学生 | 座位 | 时序(16:00→) | 均分 | 专注率 |")
    lines.append("|---|---|---|---|---|")
    for sid in ranking:
        rows = per[sid]
        strip = "".join(GLYPH[m.body["state"]] for m in rows)
        focused = sum(1 for m in rows if m.body["state"] == "focused") / len(rows)
        seat = next((t[5:] for t in rows[0].tags if t.startswith("seat:")), "?")
        flag = " ⚠️" if sid in promoted_at else ""
        lines.append(f"| {sid}{flag} | {seat} | `{strip}` "
                     f"| {avg_q(sid):.2f} | {focused:.0%} |")
    lines.append("")
    lines.append("> 评估口径:运动形态代理(伏案微动=书写/大幅动作=分心/长时间全静=发呆),"
                 "全班相对刻度;单窗口不下结论,连续证据才升格。"
                 "提升置信 = 设备侧换更强检测器,信封与本管线不变。")
    report = "\n".join(lines)

    # 报告本身也是一条记忆:班级 scope,分享给老师,自然衰减
    await file_memory(teacher, {"text": report[:400] + " …", "full": True},
                      kind="digest", salience=0.85, tags=["digest", "lesson-report"],
                      audience=["teacher:wang"], source="lesson-report", t=clk())

    # 给老师的提醒走策略闸:一条聚合通知,不为每个学生刷屏
    if watch:
        r = await gate.invoke("notify", "send",
                              {"text": f"本节课建议关注:{', '.join(watch)}"
                                       f"(低质量窗口证据≥3;详情见课堂报告)"},
                              importance=0.85, dedup_key="lesson-watchlist")
        assert r["ok"]

    out_path = os.path.join(os.path.dirname(path), "report.md")
    with open(out_path, "w") as f:
        f.write(report + "\n")

    print()
    print(report)
    print(f"\n📣 发给老师(过策略闸,聚合 1 条):{inbox}")
    print(f"\n报告已写入:{out_path};班级 scope 也存了一份 digest(audience=teacher)。")


if __name__ == "__main__":
    asyncio.run(main())
