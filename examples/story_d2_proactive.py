"""
用户故事 D2 · 主动干预——脑在没人提问时自己出手

Vincent 之前设了一个到期的待办。到点时，心跳 tick() 让 watcher 发现它，主动调用一个
真 LLM「提醒」agent，由它写一句贴心的催办并存回脑。脑不是被动问答，它会主动够出来。

    python examples/story_d2_proactive.py
"""
from _agentbrain import NOW, Scenario, banner  # first: sets sys.path for the rest

from pyagent.agent import Agent  # noqa: E402
from pyagent.tool import ToolRegistry  # noqa: E402

from brain.capabilities import todo as todo_capability  # noqa: E402

from integrations.pyagent import make_brain_tools, register_agent_capability  # noqa: E402

NOTIFY_SYSTEM_PROMPT = (
    "You are a gentle reminder agent inside a personal brain. You are handed a due "
    "task. Write ONE short, warm, encouraging nudge (in the user's language), then "
    "save it with remember(kind='intervention', salience=0.8, tags=['intervention']). "
    "Keep it to a single sentence. Then reply with that sentence."
)


def main() -> None:
    s = Scenario()
    banner("用户故事 D2 · 到期待办 → 心跳上脑主动调用真·提醒 agent 催办")

    vincent = s.add_user("vincent")

    # 1) 装上 todo 能力（自带「到期就提醒」的主动 watcher）
    s.run(todo_capability.install(vincent))

    # 2) 注册一个真 LLM「notify」agent 作为总线能力（watcher 会调用它）
    def notify_factory() -> Agent:
        reg = ToolRegistry()
        for t in make_brain_tools(vincent, s.bridge, subject="vincent", source="notify"):
            reg.register(t)
        return Agent(llm=s.llm, tool_registry=reg, system_prompt=NOTIFY_SYSTEM_PROMPT,
                     max_rounds=4, enable_logging=False)

    register_agent_capability(
        vincent, s.bridge, "notify", notify_factory,
        {"description": "compose & save a warm reminder", "internal": True,
         "actions": {"send": {}}},
        prompt_builder=lambda action, args: (
            f"The following task is now due: 「{args.get('title') or args.get('text')}」。"
            "请写一句温柔的催办并保存。"),
    )

    # 3) Vincent 早先设的提醒（用工具直接建一条到期 todo，模拟「周五到了」）
    print("\n（情景：Vincent 几天前设了『周五交团队报告』的提醒，现在周五到了。）")
    s.run(vincent.bus.invoke("todo", "add",
                             {"title": "交团队报告", "due": NOW - 1}))

    # 4) 心跳：先遗忘，再让 watcher 检查记忆并主动出手
    print("\n💓 tick()：脑开始一次心跳……")
    res = s.run(vincent.tick())
    print(f"   心跳完成：watcher 数={res['watchers']}，本次遗忘={res['forgotten']}")

    s.show_memory("vincent", title="心跳之后（应出现一条 source=notify 的主动 intervention）")
    print("\n要点：tick() = 先遗忘，再让 watcher 按需 invoke agent——"
          "主动性是内核能力，且被调用的是一个真 LLM agent，不是写死的字符串。")
    s.close()


if __name__ == "__main__":
    main()
