"""
用户故事 D1 · 接入一个真 LLM 子 agent（study-coach）

Vincent 只管用自然语言说话。分诊 agent 决定：要不要记、怎么归档、要不要转给某个
注册在总线上的 agent。学习教练是一个真正的 LLM 子 agent——它会 recall 学生的历史、
给出针对性建议，再把建议 ingest 回脑。整条链路双向跑通，不是 echo 桩。

    python examples/story_d1_coach.py
"""
from _agentbrain import Scenario, banner


def main() -> None:
    s = Scenario()
    banner("用户故事 D1 · 自然语言 → 分诊 → 调度给真·学习教练 → 建议回灌")

    vincent = s.add_user("vincent")
    reg = s.add_coach("vincent")            # 真 LLM 子 agent 注册成总线能力
    print(f"已注册能力：coach（铸造了 scoped key：{'key' in reg}）")

    for msg in [
        "顺便说一句，我对青霉素过敏。",                       # 事实 → 记 fact，不调度
        "今天天气还不错哈。",                                 # 闲聊 → 多半不记
        "这周数学课我老走神，作业也没怎么做，有点焦虑。",     # 学业困扰 → 记 observation + 调度 coach
    ]:
        s.tell("vincent", msg)

    rows = s.show_memory("vincent", title="最终：脑中还活着的记忆（看 source 谁写的）")
    coach_notes = [m for m in rows if m.source == "coach"]
    print(f"\n🤝 教练写回了 {len(coach_notes)} 条记忆——脑→agent（调度）与 agent→脑"
          f"（回灌）双向都通了。")
    s.close()


if __name__ == "__main__":
    main()
