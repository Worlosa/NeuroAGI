"""
fullduplex_life.py — 全双工的一天：杂乱信号流入，关键时刻当场出手，夜里睡眠整理

这是 README「全双工」章节的可运行叙事（零依赖，无需 LLM/网络）：

    上行  录音笔(asr) / 眼镜(vision) / 手环(sensor:hr) 杂乱信号走同一个信封流入，
          感知器过滤：噪声不留痕、要点归档、正常读数丢弃。
    反射  22:40 夜跑心率 178 —— 反射弧在 ingest 这一次调用内出手（不等心跳）：
          手环立刻听到「停下休息」，告警能力被 page；urgent 重要度绕过勿扰闸。
          心率持续偏高也不会每分钟唠叨一次（refractory 不应期）。
    礼貌  同一深夜一个不紧急的念头（importance 0.6）过策略闸被延期到次日早上。
    双工  手环下线后脑还有话说 —— 话排进 outbox 等着；次日重连，积压逐条补达。
    睡眠  03:00 调度器叫醒 sleep 能力：当天原始记录压成 1 条 digest，旧噪声衰减。

host 全程只有 ingest + tick（+ 设备连/断）。运行：

    python3 examples/fullduplex_life.py
"""
from __future__ import annotations

import asyncio
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from brain import Brain, InMemoryStore  # noqa: E402

from cortex import (  # noqa: E402
    Channels,
    Ingress,
    PolicyGate,
    Reflex,
    file_memory,
    ingest_signal,
    install_scheduler,
    make_sensor_perceiver,
    schedule,
)

NOW = 1_000_000_000.0          # 仿真 D1 00:00（注入时间，确定可复现）
HOUR, DAY = 3600.0, 86400.0
SUBJECT = "vincent"

NOISE = ("听不清", "广播", "下一站", "闲聊")


def hr_(ch="-"):
    print(ch * 72)


async def main() -> None:
    brain = Brain(InMemoryStore(), subject=SUBJECT)
    clock = {"t": NOW + 8.5 * HOUR}                     # D1 08:30
    clk = lambda: clock["t"]

    # ---- 组装全双工 runtime（与 brain/server.py 同构，这里手工接线给你看）---- #
    channels = Channels(brain, clock=clk)
    channels.install()
    gate = PolicyGate(brain, quiet=(22.0, 8.0), daily_budget=3,
                      clock=clk, day_anchor=NOW)        # urgent_at 默认 0.95
    await gate.install()
    install_scheduler(brain, clock=clk)
    reflex = Reflex(brain, gate=gate, channels=channels, refractory=600.0, clock=clk)

    ing = Ingress(brain, clock=clk)

    async def perceive_asr(b, m):                       # 杂乱转写：滤噪、提要点
        text = m.body.get("text", "")
        if any(k in text for k in NOISE):
            return
        await file_memory(b, {"text": text}, kind="observation", salience=0.5,
                          tags=sorted(set(m.tags)), source=m.body.get("device"),
                          t=m.body.get("at"))

    ing.register("asr", perceive_asr)
    ing.register("vision", perceive_asr)
    ing.register("sensor", make_sensor_perceiver(      # 正常读数 = 噪声，丢弃
        lambda body: {"text": f"心率偏高 {body['data']['hr']}", "salience": 0.6,
                      "tags": ["dim:健康"]}
        if (body.get("data") or {}).get("hr", 0) >= 100 else None))
    ing.install()

    # 告警能力 + 反射规则：心率 >= 160 当场出手
    paged: list[dict] = []

    async def alert(action, args):
        paged.append(args)
        return {"ok": True}

    await brain.bus.register("alert", kind="local", handler=alert,
                             manifest={"internal": True, "actions": {"page": {}}})
    reflex.rule("sensor:hr", lambda body: {
        "say": f"心率 {body['data']['hr']}，立刻停下来休息",
        "cap": "alert", "action": "page", "args": {"hr": body["data"]["hr"]},
        "importance": 0.97, "key": "hr-high",
    } if (body.get("data") or {}).get("hr", 0) >= 160 else None)

    # 早间提醒走的出口：notify 只是「对手环说话」
    async def notify(action, args):
        return await channels.say(args.get("text", ""), device="band",
                                  importance=0.6)

    await brain.bus.register("notify", kind="local", handler=notify,
                             manifest={"internal": True, "actions": {"send": {}}})

    # 睡眠整理（脚本版 digest；真 LLM 版见 integrations/pyagent/extension.py）
    async def sleep_handler(action, args):
        t = clk()
        rows = await brain.store.query(SUBJECT, include_forgotten=False, limit=2000)
        today = [m for m in rows if m.kind in ("observation", "note")
                 and t - DAY < m.happened_at <= t]
        if today:
            text = "；".join(str(m.body.get("text")) for m in
                             sorted(today, key=lambda m: m.happened_at))
            dm = await brain.remember({"text": f"昨日要点：{text}",
                                       "absorbed": len(today)},
                                      kind="digest", salience=0.8, source="sleep",
                                      happened_at=t)
            dm.created_at = dm.last_seen_at = t
            await brain.store.update(dm)
            for m in today:
                await brain.forget(m.id)
        n = await brain.memories.decay_sweep(SUBJECT, t=t)
        return {"absorbed": len(today), "forgotten": n}

    await brain.bus.register("sleep", kind="local", handler=sleep_handler,
                             manifest={"internal": True, "actions": {"run": {}}})
    await schedule(brain, "sleep", action="run",
                   at=NOW + DAY + 3 * HOUR, every=DAY, t=clk())   # 每夜 03:00

    # ---- D1 白天：手环上线，杂乱信号流入 ---------------------------------- #
    hr_("=")
    print("D1 08:30  手环上线（一条双工连接 = 一个 send 回调）")
    band_heard: list[str] = []

    async def band_send(payload):
        band_heard.append(payload["text"])
        print(f"          📳 手环收到: {payload['text']!r}")

    await channels.attach("band", band_send)

    async def feed(modality, device, *, text=None, data=None):
        await ingest_signal(brain, modality=modality, device=device, text=text,
                            data=data, t=clk(), reflex=reflex)

    print("D1 白天   杂乱信号流入：转写噪声、会议要点、画面、正常心率")
    await feed("asr", "pen", text="下一站 西二旗（车厢广播，听不清）")
    await feed("asr", "pen", text="评审定了：周五前交周报提纲")
    clock["t"] = NOW + 12 * HOUR
    await feed("vision", "glasses", text="白板：Q3 OKR 三条")
    await feed("sensor:hr", "band", data={"hr": 66})
    await brain.tick(t=clk())                            # 慢路径：心跳消化 inbox
    kept = await brain.recall(kind="observation", reinforce_on_recall=False, t=clk())
    print(f"          tick 后留下 {len(kept)} 条要点（噪声与正常读数没留痕）")
    assert len(kept) == 2 and paged == []

    # ---- D1 22:40 夜跑：反射弧当场出手 ------------------------------------ #
    hr_()
    print("D1 22:40  夜跑，心率飙到 178 —— 注意：下面没有任何 tick")
    clock["t"] = NOW + 22 * HOUR + 40 * 60
    await feed("sensor:hr", "band", data={"hr": 178})
    assert band_heard and paged == [{"hr": 178}]
    print("          ✓ 反射在 ingest 这一次调用内完成：手环已被提醒、alert 已被 page")
    print("          ✓ 22:40 在勿扰时段内 —— importance 0.97 ≥ urgent_at，紧急直行")

    clock["t"] += 120
    await feed("sensor:hr", "band", data={"hr": 175})
    assert len(band_heard) == 1 and len(paged) == 1
    print("D1 22:42  心率仍高：不应期内不重复唠叨（refractory）")

    print("D1 22:50  一个不紧急的念头（importance 0.6）想开口 → 过策略闸")
    clock["t"] = NOW + 22 * HOUR + 50 * 60
    r = await gate.invoke("notify", "send",
                          {"text": "白天说周五要交周报提纲，要不要现在列两条？"},
                          importance=0.6, dedup_key="weekly-report")
    assert not r["ok"] and r.get("deferred_until")
    print("          ✓ 勿扰时段：被延期到次日 08:00（写成一条 schedule，不是丢掉）")

    print("D1 23:30  手环下线。脑临睡前还有一句话 → 进 outbox 排队")
    clock["t"] = NOW + 23.5 * HOUR
    channels.detach("band")
    await channels.say("明早跑步前先量个静息心率", device="band", importance=0.5)
    assert len(band_heard) == 1

    # ---- D2 03:00 睡眠整理 -------------------------------------------------- #
    hr_()
    print("D2 03:00  心跳到点，调度器叫醒 sleep：当天原始记录压成 1 条 digest")
    clock["t"] = NOW + DAY + 3 * HOUR
    await brain.tick(t=clk())
    digests = await brain.recall(kind="digest", reinforce_on_recall=False, t=clk())
    assert len(digests) == 1
    print(f"          digest: {digests[0].body['text']!r}"
          f"（吸收 {digests[0].body['absorbed']} 条原始记录）")

    # ---- D2 早晨：延期的干预放行，重连补达 ---------------------------------- #
    hr_()
    print("D2 08:30  心跳：昨晚被延期的念头重新过闸（白天 + 预算已重置）→ 放行")
    clock["t"] = NOW + DAY + 8.5 * HOUR
    await brain.tick(t=clk())

    print("D2 08:31  手环重连：离线期间积压的话逐条补达（按时间序）")
    n = await channels.attach("band", band_send)
    assert n == 2, n
    assert band_heard[1] == "明早跑步前先量个静息心率"
    assert "周报提纲" in band_heard[2]

    hr_("=")
    print("收尾盘点：")
    print(f"  手环全程听到 {len(band_heard)} 句：紧急 1 句（实时）+ 补达 2 句（重连）")
    refl = await brain.recall(kind="reflex", reinforce_on_recall=False, t=clk())
    pol = await brain.recall(kind="policy", reinforce_on_recall=False, t=clk())
    print(f"  审计：kind=reflex {len(refl)} 条、kind=policy {len(pol)} 条 —— "
          "脑记得自己每次出手与忍住")
    print("\n全双工闭环 ✓ 上行信封流入 · 反射实时出手 · 礼貌延期 · 离线排队重连补达 · 夜间睡眠整理")


if __name__ == "__main__":
    asyncio.run(main())
