"""
classroom_semester.py — 全量回放：同一节课的设备信号 × N 节课，看长时程行为(零依赖)

上游信号只有 45 秒（classroom_eye 的 signals.jsonl）。本例把它当【全量数据】
回放成 N 节课（每天一节,时间轴真实推进），验证单课验证不了的四件事：

  1. 跨课证据累积   课内"窗口级"假设之上,再长出"课级"假设：课均质量偏低的
                    lesson-summary(kind="fact", tag=lesson-low) 连续 3 节课
                    → 升格「连续多节课学习质量偏低」→ 通知升级。
  2. 课后压缩       每课结束把每生 9 条窗口观察压成 1 条 lesson-summary,
                    遗忘原始窗口（= sleep_consolidate 的零依赖同构）。
  3. 规模控制       累计写入随 N 线性增长,活跃记忆数恒定 —— 膨胀被遗忘
                    内生地解决,不是治理出来的。
  4. 自然衰减       第 1 课的 lesson-summary 到第 N 课时 effective salience
                    可见地衰减；常被 recall 的（关注名单相关）活得更久。

诚实口径：回放不产生新信息 —— 每课同分布,趋势线必然是平的；座位漏检不会
因回放补全;"训练"在零参数方案里指阈值校准,需要人工标注,不是重复回放。

    python3 examples/classroom_semester.py [signals.jsonl] [--lessons 10]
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

from brain import Brain, InMemoryStore, effective_salience  # noqa: E402

from cortex import HypothesisEngine, PolicyGate, file_memory  # noqa: E402

DEFAULT_SIGNALS = os.path.join(os.path.dirname(ROOT), "classroom_eye", "out",
                               "signals.jsonl")
T0 = 1_000_000_000.0
DAY = 86400.0
LOW_Q, LOW_LESSON = 0.45, 0.55
GLYPH = {"focused": "█", "neutral": "▒", "restless": "✗", "still": "·"}


async def main() -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("signals", nargs="?", default=DEFAULT_SIGNALS)
    ap.add_argument("--lessons", type=int, default=60)   # 默认跑到遗忘稳态(~47 天拐点)之后
    a = ap.parse_args()
    path, n_lessons = a.signals, a.lessons

    signals = [json.loads(line) for line in open(path)]
    students = sorted({s["student"] for s in signals})
    windows = sorted({(s["t_start"], s["t_end"]) for s in signals})
    by_window: dict[tuple, list[dict]] = {}
    for s in signals:
        by_window.setdefault((s["t_start"], s["t_end"]), []).append(s)

    print(f"全量回放：{len(students)} 人 × {len(windows)} 窗 × {n_lessons} 节课"
          f"（每天 16:00 一节,时间轴真实推进 {n_lessons} 天）\n")

    store = InMemoryStore()
    clock = {"t": T0}
    clk = lambda: clock["t"]

    brains = {sid: Brain(store, subject=f"student:{sid}") for sid in students}
    engines: dict[str, HypothesisEngine] = {}
    for sid, b in brains.items():
        e = HypothesisEngine(b, clock=clk, gain=0.35, promote_at=0.7,
                             auto_cluster=False)
        e.rule("attention:low", "课堂专注度持续偏低，建议关注", dimension="课堂专注")
        e.rule("lesson-low", "连续多节课学习质量偏低，需要干预", dimension="跨课质量")
        engines[sid] = e

    teacher = Brain(store, subject="class:fschool",
                    reads=[f"student:{s}" for s in students])
    inbox: list[str] = []

    async def notify(action, args_):
        inbox.append(args_.get("text", ""))
        return {"ok": True}

    await teacher.bus.register("notify", kind="local", handler=notify,
                               manifest={"internal": True, "actions": {"send": {}}})
    gate = PolicyGate(teacher, quiet=None, daily_budget=2, min_importance=0.5,
                      cooldown=3600, clock=clk, day_anchor=T0)
    await gate.install()

    window_promoted: dict[str, int] = {}     # sid -> 升格课次（课内窗口级）
    lesson_promoted: dict[str, int] = {}     # sid -> 升格课次（跨课课级）
    first_digest_id: dict[str, int] = {}
    total_alive_after: list[int] = []

    async def alive_count() -> int:
        n = 0
        for sid in students:
            n += len(await brains[sid].recall(limit=300, reinforce_on_recall=False,
                                              t=clk()))
        return n

    for lesson in range(1, n_lessons + 1):
        lesson_t0 = T0 + (lesson - 1) * DAY
        # —— 上课：回放窗口信号（idem 带课次,设备重传安全且跨课不冲突）——
        for w in windows:
            clock["t"] = lesson_t0 + w[1]
            for sig in by_window[w]:
                sid = sig["student"]
                tags = ["modality:vision:attention", "device:classroom-cam-01",
                        f"state:{sig['state']}", "dim:课堂专注"]
                if sig["quality"] < LOW_Q:
                    tags.append("attention:low")
                await teacher.bus.ingest({
                    "subject": f"student:{sid}", "kind": "observation",
                    "source": "classroom-cam-01", "tags": tags, "salience": 0.5,
                    "idem": f"cam01-L{lesson}-{sid}-{w[0]}",
                    "body": {"text": f"L{lesson} +{w[0]:.0f}s {sig['state']}"
                                     f" q={sig['quality']}",
                             "lesson": lesson, "quality": sig["quality"],
                             "state": sig["state"]},
                })
                m = (await brains[sid].recall(kind="observation", limit=1,
                                              reinforce_on_recall=False, t=clk()))[0]
                m.happened_at = m.created_at = m.last_seen_at = lesson_t0 + w[0]
                await store.update(m)
            for sid in students:
                await engines[sid].step()

        # —— 课后：压缩 + 课级证据 + 升格检查 + 通知 ————————————— #
        clock["t"] = lesson_t0 + 8 * 3600          # 当天稍晚做整理
        new_watch, new_persist = [], []
        for sid in students:
            b = brains[sid]
            rows = await b.recall(kind="observation", limit=50,
                                  reinforce_on_recall=False, t=clk())
            cur = sorted([m for m in rows if m.body.get("lesson") == lesson],
                         key=lambda m: m.happened_at)
            if cur:
                avg = sum(m.body["quality"] for m in cur) / len(cur)
                strip = "".join(GLYPH[m.body["state"]] for m in cur)
                low = avg < LOW_LESSON
                dm = await file_memory(
                    b, {"text": f"L{lesson} 课均 {avg:.2f} {strip}",
                        "lesson": lesson, "avg_q": round(avg, 3)},
                    kind="fact", salience=0.65 if low else 0.5,
                    tags=["lesson-summary", f"lesson:{lesson}"]
                         + (["lesson-low"] if low else []),
                    source="lesson-consolidate", t=clk())
                first_digest_id.setdefault(sid, dm.id)
                for m in cur:                       # 压缩 = 遗忘被吸收的原始窗口
                    await b.forget(m.id)
            await engines[sid].step()               # 课级 lesson-low 证据累积
            await b.tick(t=clk())                   # 自然衰减清扫

            hyps = await b.recall(kind="hypothesis", limit=5,
                                  reinforce_on_recall=False, t=clk())
            for h in hyps:
                if h.body.get("status") != "promoted":
                    continue
                if h.body.get("rule") == "attention:low" and sid not in window_promoted:
                    window_promoted[sid] = lesson
                    new_watch.append(sid)
                if h.body.get("rule") == "lesson-low" and sid not in lesson_promoted:
                    lesson_promoted[sid] = lesson
                    new_persist.append(sid)

        if new_persist:
            r = await gate.invoke("notify", "send",
                                  {"text": f"L{lesson}【升级】连续多节课质量偏低："
                                           f"{', '.join(new_persist)}，建议课下干预"},
                                  importance=0.95, dedup_key=f"persist-L{lesson}")
            assert r["ok"]
        elif new_watch:
            await gate.invoke("notify", "send",
                              {"text": f"L{lesson} 建议关注：{', '.join(new_watch)}"},
                              importance=0.85, dedup_key=f"watch-L{lesson}")

        alive = await alive_count()
        total_alive_after.append(alive)
        marks = (f"  关注+{len(new_watch)}" if new_watch else "") + \
                (f"  跨课升格+{len(new_persist)}: {','.join(new_persist)}"
                 if new_persist else "")
        if lesson <= 5 or lesson % 10 == 0 or marks or \
                (len(total_alive_after) > 1 and alive == total_alive_after[-2]
                 and (len(total_alive_after) < 3 or total_alive_after[-3] != alive)):
            print(f"L{lesson:>2} 课后整理：压缩 {len(students) * len(windows)} 窗 → "
                  f"{len(students)} 条课摘要;活跃记忆 {alive}{marks}")

    # ——————————————————— 期末纵向报告 ——————————————————— #
    all_ids = 0
    for sid in students:
        all_ids += len(await store.query(f"student:{sid}", include_forgotten=True,
                                         limit=100000))
    lines = []
    lines.append(f"# 跨课纵向报告 · {n_lessons} 节课全量回放 · {len(students)} 人")
    lines.append("")
    lines.append("> 口径：同一 45s 信号源回放（每课同分布,趋势线必然平直）。"
                 "本报告验证的是长时程【机制】：跨课证据累积、课后压缩、规模控制、自然衰减。")
    lines.append("")
    lines.append("## 跨课持续低质量（课级假设升格,建议课下干预）")
    lines.append("")
    for sid in sorted(lesson_promoted, key=lesson_promoted.get):
        hyp = [h for h in await brains[sid].recall(kind="hypothesis", limit=5,
                                                   reinforce_on_recall=False, t=clk())
               if h.body.get("rule") == "lesson-low"]
        conf = hyp[0].body["confidence"] if hyp else "?"
        ev = len(hyp[0].body["evidence"]) if hyp else "?"
        lines.append(f"- **{sid}** 第 {lesson_promoted[sid]} 节课升格"
                     f"（证据 {ev} 节课,置信 {conf}）")
    lines.append("")
    lines.append("## 长时程机制验证")
    lines.append("")
    steady = total_alive_after[-1]
    knee = next((i + 1 for i in range(len(total_alive_after) - 1)
                 if total_alive_after[i] == steady), n_lessons)
    lines.append(f"- **规模控制**：累计写入 {all_ids} 条,活跃 {steady} 条。"
                 f"压缩把每课持久记忆从 {len(windows) * len(students)} 降到 "
                 f"{len(students)}（-{1 - len(students) / (len(windows) * len(students)):.0%}）;"
                 f"摘要(salience≈0.5,半衰 14 天)约 47 天后跌破遗忘线 —— 活跃数在 "
                 f"L{knee} 起恒定为 {steady},膨胀被遗忘内生地封顶,不是治理出来的")
    sid0 = min(first_digest_id) if first_digest_id else None
    if sid0:
        m1 = await store.get(first_digest_id[sid0])
        eff = effective_salience(m1, clk())
        gone = "已被遗忘" if m1.forgotten_at else f"effective={eff:.3f}"
        lines.append(f"- **自然衰减**：{sid0} 第 1 课摘要 salience={m1.salience} → "
                     f"{n_lessons} 天后{gone}"
                     f"（半衰期 14 天;无人翻看就淡出,被 recall 即续命）")
    wp_curve = {}
    for sid, l in window_promoted.items():
        wp_curve[l] = wp_curve.get(l, 0) + 1
    curve = " → ".join(f"L{l}:+{wp_curve[l]}" for l in sorted(wp_curve))
    lines.append(f"- **两层假设,口径不同**：窗口级 = 累计 ≥3 个低质量窗口（跨课累计,"
                 f"宽口径预警:{curve},共 {len(window_promoted)} 人）;课级 = ≥3 节"
                 f"课均偏低（严口径干预:第 "
                 f"{min(lesson_promoted.values()) if lesson_promoted else '-'} 课起,"
                 f"共 {len(lesson_promoted)} 人）。逐层都要重新积累证据,干预只认严口径")
    lines.append(f"- **介入克制**：{n_lessons} 节课共发出 {len(inbox)} 条通知"
                 f"（策略闸聚合;升格只在状态改变时通知一次,不重复唠叨）")
    lines.append("")
    lines.append("## 全员课均(同分布回放,各课一致)")
    lines.append("")
    per_avg = []
    for sid in students:
        sums = [m for m in await brains[sid].recall(kind="fact", limit=50,
                                                    reinforce_on_recall=False, t=clk())
                if "lesson-summary" in m.tags]
        if sums:
            per_avg.append((sum(m.body["avg_q"] for m in sums) / len(sums), sid,
                            len(sums)))
    per_avg.sort()
    lines.append("| 学生 | 课均 | 在档课摘要 | 跨课状态 |")
    lines.append("|---|---|---|---|")
    for avg, sid, n in per_avg[:12]:
        st = "🔴持续偏低" if sid in lesson_promoted else (
            "⚠️课内关注" if sid in window_promoted else "")
        lines.append(f"| {sid} | {avg:.2f} | {n} | {st} |")
    lines.append(f"| …（其余 {len(per_avg) - 12} 人略,完整数据在脑内可 recall） | | | |")
    report = "\n".join(lines)

    out_path = os.path.join(os.path.dirname(path), "report_semester.md")
    with open(out_path, "w") as f:
        f.write(report + "\n")
    print()
    print(report)
    print(f"\n📣 通知流水（{len(inbox)} 条）：")
    for t in inbox:
        print(f"   · {t}")
    print(f"\n报告已写入:{out_path}")


if __name__ == "__main__":
    asyncio.run(main())
