"""
multimodal_life.py — 多硬件 · 一个信封 · 从噪声中渐进建模 · 受策略约束的主动介入

ASR 只是第一种硬件。这里演示三种设备走【同一条】入口管道，零内核改动：

    录音笔 recorder  (asr)         嘈杂转写 → 感知器提炼/丢噪声
    智能眼镜 glasses (vision)      画面描述 → 直接归档
    手环 band        (sensor:hr)   心率读数 → 阈值规则（不需要 LLM）
    体脂秤 scale     (sensor:weight) 新设备还没接感知器 → 进 deadletter，不丢

然后是这套架构的两个关键派生层（cortex/，零依赖）：

  hypothesis —— 反复出现的「想换工作」碎片自动聚成一条候选需求假设，
                证据逐条累积、置信度渐进上升，过阈值才升格（绝不一惊一乍）；
  policy     —— 升格触发主动介入，但介入要过策略闸：深夜命中勿扰时段
                自动延期成一条 schedule，次日早上由普通 scheduler 重新过闸。

host 全程只有 ingest + tick。运行（零依赖，无需 LLM/pyagent/网络）：

    python3 examples/multimodal_life.py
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
    HypothesisEngine,
    Ingress,
    PolicyGate,
    SemanticIndex,
    file_memory,
    ingest_signal,
    install_scheduler,
    make_sensor_perceiver,
)

NOW = 1_000_000_000.0          # 仿真 D1 00:00（注入时间，确定可复现）
HOUR, DAY = 3600.0, 86400.0
SUBJECT = "vincent"


def hr_(ch="="):
    print(ch * 72)


def hhmm(s):
    h, m = s.split(":")
    return int(h) * HOUR + int(m) * 60


# --------------------------------------------------------------------------- #
#  各模态的感知器（脚本化规则；真实形态下 asr 感知器换成 LLM triage agent，
#  见 integrations/pyagent/runtime.make_triage_perceiver —— 同一个插槽）
# --------------------------------------------------------------------------- #
NOISE = ("听不清", "下一站", "广播", "广告", "无对话", "闲聊")
NEG = ("烦", "心累", "睡不着", "压力")
DIMS = ((("心率", "体检", "跑步"), "健康"), (("OKR", "需求", "评审"), "工作"))


def make_asr_perceiver():
    async def perceive_asr(b, m) -> None:
        text = m.body.get("text", "")
        if any(k in text for k in NOISE):
            return                                     # 环境噪声 → 不留痕
        tags = set(m.tags)
        if any(k in text for k in NEG):
            tags.add("emotion:negative")
        for kws, dim in DIMS:
            if any(k in text for k in kws):
                tags.add(f"dim:{dim}")
        if "换工作" in text:                            # 提炼，不存原始转写
            head = text.split("，")[0][:14]
            distilled = f"提到想换工作（{head}）"
        else:
            distilled = f"[听写] {text[:30]}"
        await file_memory(b, {"text": distilled}, kind="observation",
                          salience=0.6, tags=sorted(tags),
                          source=m.body["device"], t=m.body["at"])
    return perceive_asr


def make_vision_perceiver():
    async def perceive_vision(b, m) -> None:
        await file_memory(b, {"text": f"[眼镜] {m.body.get('text', '')}"},
                          kind="observation", salience=0.4, tags=sorted(m.tags),
                          source=m.body["device"], t=m.body["at"])
    return perceive_vision


def hr_rule(body):
    hr = (body.get("data") or {}).get("hr", 0)
    if hr <= 95:
        return None                                    # 正常读数 → 噪声
    return {"text": f"静息心率 {hr}，连续偏高", "tags": ["dim:健康"], "salience": 0.6}


# --------------------------------------------------------------------------- #
#  事件流：四种设备、四天（day, 时刻, modality, device, payload）
# --------------------------------------------------------------------------- #
EVENTS = [
    (1, "07:30", "sensor:hr", "band", {"data": {"hr": 72}}),
    (1, "08:05", "asr", "recorder", {"text": "下一站西二旗…（车厢广播 听不清）"}),
    (1, "10:10", "asr", "recorder",
     {"text": "这版需求又被推翻了，烦死了，真想换工作", "speaker": "vincent"}),
    (1, "14:00", "vision", "glasses", {"text": "白板：Q3 OKR 评审改到周五 17:00"}),
    (1, "21:15", "asr", "recorder",
     {"text": "刷到一个挺心动的JD，又想换工作了", "speaker": "vincent"}),
    (2, "07:30", "sensor:hr", "band", {"data": {"hr": 97}}),
    (2, "12:30", "asr", "recorder",
     {"text": "和老张吃饭又聊到换工作的事，他劝我想清楚", "speaker": "vincent"}),
    (2, "16:00", "sensor:weight", "scale", {"data": {"kg": 71.5}}),   # 没接感知器
    (2, "20:05", "asr", "recorder", {"text": "今天又加班，心累", "speaker": "vincent"}),
    (3, "19:00", "vision", "glasses", {"text": "餐桌：一家人吃晚饭"}),
    (3, "22:40", "asr", "recorder",
     {"text": "翻来覆去睡不着，脑子里还在想换工作", "speaker": "vincent"}),
    (4, "08:30", "sensor:hr", "band", {"data": {"hr": 99}}),
]


async def main() -> None:
    brain = Brain(InMemoryStore(), subject=SUBJECT)
    clock = {"t": NOW}
    clk = lambda: clock["t"]

    # —— 主动介入的出口（真实形态是 app 推送 / TTS）——
    async def notify(action, args):
        text = args.get("text", "")
        print(f"      📣 主动介入：{text}")
        await file_memory(brain, {"text": text}, kind="intervention",
                          salience=0.8, tags=["intervention"],
                          source="notify", t=clk())
        return {"ok": True}

    await brain.bus.register("notify", kind="local", handler=notify,
                             manifest={"internal": True, "actions": {"send": {}}})

    # —— 策略闸：勿扰 22:00-08:00、每日最多 3 次、同一件事冷却 2h ——
    gate = PolicyGate(brain, quiet=(22.0, 8.0), daily_budget=3,
                      min_importance=0.5, cooldown=2 * HOUR,
                      clock=clk, day_anchor=NOW)
    await gate.install()

    # —— 需求假设引擎：升格 = 记 focus + 过闸主动确认 ——
    index = SemanticIndex()

    async def promote(b, hyp):
        # cluster 出身的假设没有维度名（那是 LLM 归纳的活），截一段当 focus 词
        dim = hyp.body.get("dimension") or hyp.body["text"][:12]
        await file_memory(b, {"text": dim, "note": hyp.body.get("text", "")},
                          kind="focus", salience=0.95, source="hypothesis",
                          tags=["focus", f"dim:{dim}"], t=clk())
        r = await gate.invoke(
            "notify", "send",
            {"text": f"我注意到你最近反复提到「{hyp.body['text']}」"
                     f"（{len(hyp.body['evidence'])} 次）。要不要我帮你把想法整理一下？"},
            importance=0.9, dedup_key=f"hyp:{hyp.id}")
        if not r.get("ok") and "deferred_until" in r:
            dh = (r["deferred_until"] - NOW) % DAY / HOUR
            dd = int((r["deferred_until"] - NOW) // DAY) + 1
            print(f"      🌙 命中勿扰时段 → 延期到 D{dd} {int(dh):02d}:00 再说（策略闸）")

    engine = HypothesisEngine(brain, index=index, clock=clk,
                              gain=0.35, promote_at=0.8,
                              match_sim=0.3, cluster_k=3, cluster_sim=0.3,
                              on_promote=promote)
    engine.rule("emotion:negative", "情绪持续低落，需要关怀", dimension="情绪")

    # —— 多模态入口：一个信封，按模态插感知器 ——
    ing = Ingress(brain, clock=clk, max_attempts=2)
    ing.register("asr", make_asr_perceiver())
    ing.register("vision", make_vision_perceiver())
    ing.register("sensor:hr", make_sensor_perceiver(hr_rule))
    # 注意：体脂秤(sensor:weight) 故意没注册 → 信号进 deadletter，待接入不丢失

    ing.install()                 # 感知（watcher 顺序即认知顺序）
    engine.install()              # 建模
    install_scheduler(brain, clock=clk)   # 调度（含策略闸延期的再入）

    hr_()
    print("  多模态 · 一个信封 · 渐进建模 · 策略化主动介入   （零依赖，host 只 ingest+tick）")
    hr_()

    async def alive():
        return await brain.recall(limit=400, reinforce_on_recall=False, t=clk())

    last_day = 0
    for day, tm, modality, device, payload in EVENTS:
        clock["t"] = NOW + (day - 1) * DAY + hhmm(tm)
        if day != last_day:
            print(f"\n—— D{day} ——")
            last_day = day
        before = {m.id for m in await alive()}
        desc = payload.get("text") or str(payload.get("data"))
        print(f"D{day} {tm} ⟵ {device}[{modality}]: {desc[:40]}")
        await ingest_signal(brain, modality=modality, device=device,
                            t=clk(), **payload)
        await brain.tick(t=clk())
        for m in await alive():
            if m.id in before or m.kind in ("inbox", "schedule", "policy", "focus"):
                continue
            mark = {"observation": "🧠归档", "hypothesis": "💡假设",
                    "deadletter": "📮死信", "intervention": "📣介入"}.get(m.kind, m.kind)
            extra = ""
            if m.kind == "hypothesis":
                extra = f"  conf={m.body['confidence']} evidence={len(m.body['evidence'])}"
            text = m.body.get("text") or (
                f"{m.body.get('modality')} {m.body.get('data')} ({m.body.get('error')})")
            print(f"      ↳{mark} [{m.kind}] :: {str(text)[:52]}{extra}")

    # ——————————————————————————————————————————————————————————————— #
    hr_()
    print(f"  4 天后 · {SUBJECT} 脑中沉淀")
    hr_()
    rows = await alive()
    for kind in ("focus", "hypothesis", "observation", "intervention",
                 "deadletter", "schedule"):
        items = [m for m in rows if m.kind == kind]
        if not items:
            continue
        print(f"\n[{kind}] ({len(items)})")
        for m in sorted(items, key=lambda x: x.happened_at):
            if kind == "hypothesis":
                bd = m.body
                print(f"   {bd['status']:9} conf={bd['confidence']:<6} "
                      f"evidence={len(bd['evidence'])} :: {bd['text'][:46]}")
            elif kind == "schedule":
                print(f"   cap={m.body['cap']} fired={m.body['fired']}")
            else:
                text = m.body.get("text") or (
                    f"{m.body.get('modality')} {m.body.get('data')} ({m.body.get('error')})")
                print(f"   src={m.source:10} :: {str(text)[:60]}")
    pol = [m for m in rows if m.kind == "policy"]
    allowed = sum(1 for m in pol if m.body.get("allowed"))
    print(f"\n[policy] 决策 {len(pol)} 次：放行 {allowed}，"
          f"拦截/延期 {len(pol) - allowed}（勿扰/冷却/预算/重要性）")

    print("""
要点：
  · 三种硬件一个信封（modality/device/speaker/confidence/at），新设备=注册一个感知器；
    没接感知器的信号进 deadletter 等待接入，绝不丢。
  · 「想换工作」4 次零散提及（其中 1 次还是半夜）被聚成一条需求假设，
    证据渐进累积，过阈值才升格为 focus —— 不靠任何关键词配置。
  · 情绪假设 3 条证据仍是 candidate（0.73 < 0.8）：不够确信就先不打扰。
  · 升格触发的主动介入命中勿扰时段 → 自动延期成 schedule → 次日早上
    scheduler 再入策略闸（重新检查预算）→ 才真正开口。
  · 真实形态：asr 感知器换成 LLM triage（make_triage_perceiver），夜里再加
    sleep 归纳（make_sleep_induction）—— 同样的插槽，内核与本文件的管线不变。""")


if __name__ == "__main__":
    asyncio.run(main())
