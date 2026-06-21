"""
用户故事 B1 · 多用户隔离

Alice 和 Bob 共用同一个底层 store，但各自只对自己的脑说话。私密记忆互不可见——
边界由 recall 的可见性规则强制，不靠约定。

    python examples/story_b1_isolation.py
"""
from _agentbrain import Scenario, banner


def main() -> None:
    s = Scenario()
    banner("用户故事 B1 · Alice / Bob 同库不同人：私密记忆互不可见")

    s.add_user("alice")
    s.add_user("bob")

    s.tell("alice", "悄悄记一下：我的保险柜密码提示是我家猫的名字。")
    s.tell("bob", "记一下：我周末喜欢去爬山。")

    s.show_memory("alice", title="Alice 能看到的")
    s.show_memory("bob", title="Bob 能看到的")

    # 隔离验证（在示例里作为叙事打印，不是断言）
    bob_view = {m.body.get("text") for m in s.recall("bob", limit=50)}
    leaked = any("保险柜" in (t or "") for t in bob_view)
    print(f"\n🔒 Bob 能看到 Alice 的私密记忆吗？ → {'是（出问题了！）' if leaked else '否 ✓'}")
    print("要点：每条记忆有 subject（归属 scope）；recall 只返回你这个 scope 能读的内容。")
    s.close()


if __name__ == "__main__":
    main()
