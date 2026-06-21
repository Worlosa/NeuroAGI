"""
用户故事 C2 · 定向分享 + 公开通知

Alice 用自然语言表达分享意图，分诊 agent 据此决定每条记忆的 audience：
  「给 bob 看」 → audience=[bob]（仅 bob 额外可读）
  「全员通知」  → audience=[*]（公开，谁都能读）
  普通私事     → audience=[]（只有自己）
可见性由 audience 决定，而非内容——不会因为内容相关就泄漏。

    python examples/story_c2_sharing.py
"""
from _agentbrain import Scenario, banner


def main() -> None:
    s = Scenario()
    banner("用户故事 C2 · 定向分享给某人 + 公开通知，互不泄漏")

    s.add_user("alice")
    s.add_user("bob")     # 同事
    s.add_user("carol")   # 局外人

    s.tell("alice", "帮我记一下，并且让 bob 也能看到：请他帮我 review 一下我的 PR。")
    s.tell("alice", "发一条全员公开通知：下周一公司放假。")
    s.tell("alice", "私人提醒（别分享）：记得周五交房租。")

    s.show_memory("alice", title="Alice 自己的全部")
    s.show_memory("bob", title="Bob 能读到的（应含定向给他的 + 公开的，不含 Alice 私事）")
    s.show_memory("carol", title="Carol 能读到的（只应有公开通知）")

    print("\n要点：分诊 agent 把自然语言里的分享意图翻成 audience 字段；"
          "可见性规则只有一句——记忆.subject ∈ 你的 scopes，或 记忆.audience 与你的 scopes 有交集。")
    s.close()


if __name__ == "__main__":
    main()
