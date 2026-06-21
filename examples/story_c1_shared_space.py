"""
用户故事 C1 · 共享空间

一家人共用一个 "family" 共享空间：每个人都能往里写、都能读到。家庭成员各自的私人
记忆仍留在自己的 scope，但只要 reads=["family"]，就能在自己的脑里同时看到家庭事务。

    python examples/story_c1_shared_space.py
"""
from _agentbrain import Scenario, banner


def main() -> None:
    s = Scenario()
    banner("用户故事 C1 · 一家三口共享 family 空间：人人读写")

    # 共享空间本身就是一个 scope，全家人对着它说话
    s.add_user("family")
    for line in [
        "妈妈说：周六全家去爷爷家吃饭。",
        "爸爸说：车该保养了，周日开去 4S 店。",
        "孩子说：下周三学校有家长会。",
    ]:
        s.tell("family", line)

    # 妈妈有自己的私人 scope，同时订阅了 family 空间
    mom = s.add_user("mom", reads=["family"])
    s.tell("mom", "私人备忘：记得给孩子买生日礼物，先别让他知道。")

    s.show_memory("family", title="family 共享空间里的事")
    s.show_memory("mom", title="妈妈的视角（自己的私事 + 家庭事务）")

    fam_view = {m.body.get("text") for m in s.recall("family", limit=50)}
    sees_private = any("生日礼物" in (t or "") for t in fam_view)
    print(f"\n👀 共享空间能看到妈妈的私人备忘吗？ → {'是（出问题了！）' if sees_private else '否 ✓'}")
    print("要点：共享只靠 subject 一个字段——写进 'family' 即全家可读，私事留在 'mom' 仍是私的。")
    s.close()


if __name__ == "__main__":
    main()
