"""
用户故事 A1 · 时序积累与自然遗忘

Vincent 像写日记一样，每天用自然语言随口对脑说话。分诊 agent 替他判断哪些值得
记、按什么重要度归档。一个月后，琐事自己淡出，重要的事实（被翻看过的）留了下来。

    python examples/story_a1_temporal.py        # 真 LLM
"""
from _agentbrain import DAY, NOW, Scenario, banner


def main() -> None:
    s = Scenario()
    banner("用户故事 A1 · Vincent 记一个月日记：琐事淡出，要紧事留存")

    s.add_user("vincent")

    # Day 0：一堆自然语言，琐碎的和重要的混在一起，全交给分诊 agent 归档
    for msg in [
        "今天午饭随便吃了个三明治。",                       # 琐事 → 低 salience / 可能不记
        "重要：我对青霉素过敏，千万要记住。",                # 持久事实 → 高 salience
        "下午音乐课特别专注，连弹了 40 分钟吉他。",          # 观察
        "刚又刷到一条没营养的短视频。",                      # 琐事
    ]:
        s.tell("vincent", msg)

    s.show_memory("vincent", title="Day 0 · 刚记下时（全部还很新鲜）")

    # 30 天后：期间 Vincent 又翻看过「过敏」这条（recall 即强化，续命）
    t30 = NOW + 30 * DAY
    print("\n⏳ …… 30 天过去。其间 Vincent 又想起并查看了过敏那条 ……")
    s.run(s.brains["vincent"].recall(query="青霉素", t=t30))      # use-it-or-lose-it
    forgotten = s.run(s.brains["vincent"].memories.decay_sweep("vincent", t=t30))
    print(f"   自然遗忘扫描：淡出了 {forgotten} 条琐碎记忆。")

    s.show_memory("vincent", t=t30, title="Day 30 · 衰减之后（按当下还剩多少 salience 排序）")

    print("\n要点：归档时的重要度（由分诊 agent 判断）+ 时间衰减 + 翻看即强化，"
          "让常用的自然变清晰、没用的自己淡出——遗忘是默认行为，不是额外功能。")
    s.close()


if __name__ == "__main__":
    main()
