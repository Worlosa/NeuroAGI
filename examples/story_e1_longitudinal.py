"""
用户故事 E1 · 综合叙事（capstone）

把前面所有能力串成一条真实的生活线：Alice 一个月里——积累私人记忆、往团队空间写、
定向分享给 Bob、发公开通知、找学习教练、时间推进让琐事衰减、最后收到一个主动提醒。
一条线上，积累 + 共享 + 衰减 + 主动干预全都一致。

    python examples/story_e1_longitudinal.py
"""
from _agentbrain import DAY, NOW, Scenario, banner  # first: sets sys.path for the rest

from pyagent.agent import Agent  # noqa: E402
from pyagent.tool import ToolRegistry  # noqa: E402

from brain.capabilities import todo as todo_capability  # noqa: E402

from integrations.pyagent import make_brain_tools, register_agent_capability  # noqa: E402


def main() -> None:
    s = Scenario()
    banner("用户故事 E1 · Alice 的一个月：积累 + 共享 + 衰减 + 主动提醒，一条线全一致")

    alice = s.add_user("alice", reads=["team"])
    bob = s.add_user("bob", reads=["team"])
    s.add_coach("alice")
    s.run(todo_capability.install(alice))

    # 一个真 notify agent（供心跳主动调用）
    def notify_factory() -> Agent:
        reg = ToolRegistry()
        for t in make_brain_tools(alice, s.bridge, subject="alice", source="notify"):
            reg.register(t)
        return Agent(llm=s.llm, tool_registry=reg, max_rounds=4, enable_logging=False,
                     system_prompt=("You are a gentle reminder agent. Given a due task, "
                                    "write ONE short warm nudge and save it with "
                                    "remember(kind='intervention', salience=0.8). Then reply it."))
    register_agent_capability(
        alice, s.bridge, "notify", notify_factory,
        {"description": "warm reminder", "internal": True, "actions": {"send": {}}},
        prompt_builder=lambda a, args: f"到期任务：「{args.get('title') or args.get('text')}」，写一句催办并保存。")

    # 第 1 周：自然语言混合输入——私事 / 团队事 / 定向 / 公开 / 学业困扰
    print("\n—— 第 1 周：日常积累 ——")
    s.tell("alice", "记一堆零碎想法：等下要不要喝杯咖啡。")               # 琐事 → 会衰减
    s.tell("alice", "重要：我对青霉素过敏。")                            # 持久事实
    s.tell("alice", "让 bob 也看到：请他 review 我的 PR。")             # 定向 audience=[bob]
    s.tell("alice", "发公开通知：周一办公室不开门。")                    # 公开 audience=[*]
    s.tell("alice", "最近复习数学总走神，有点焦虑。")                    # → 调度 coach

    print("\n—— Bob 此刻能看到的（团队 + 定向 + 公开，看不到 Alice 私事）——")
    s.show_memory("bob")

    # 一个月后：翻看要紧的，扫掉淡出的
    t30 = NOW + 30 * DAY
    print("\n—— 30 天后：翻看过敏那条续命，其余琐事自然淡出 ——")
    s.run(alice.recall(query="青霉素", t=t30))
    swept = s.run(alice.memories.decay_sweep("alice", t=t30))
    print(f"   自然遗忘：淡出 {swept} 条。")
    s.show_memory("alice", t=t30, title="Day 30 · Alice 脑中还活着的")

    # 月底：一个到期提醒，脑主动出手
    print("\n—— 月底：一个到期待办，脑主动催办 ——")
    s.run(alice.bus.invoke("todo", "add", {"title": "提交月度团队报告", "due": NOW - 1}))
    s.run(alice.tick())
    s.show_memory("alice", t=t30, title="心跳后（应多出一条 source=notify 的主动提醒）")

    print("\n要点：同一个 5 文件 2 表的内核，承载了一个人一个月的真实叙事——"
          "积累、共享、遗忘、主动，全部一致。")
    s.close()


if __name__ == "__main__":
    main()
