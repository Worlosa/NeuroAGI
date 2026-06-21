"""
P0-3 SHARED-WRITE AUTHZ — knowing a space name is no longer a write capability.

Before: subject="room:psyc201" on a remember() let ANYONE write into that space
(and `store.visible()` only ever governed reads). Now a shared space is a
governed membership: only writer/admin members may write; admin alone manages
the roster; a non-member's write is rejected.

  * non-member write to a space is refused
  * a writer member can write; an admin can write and manage members
  * writing into another USER's private scope is refused (no membership = no write)
  * removing a member revokes their write
"""
import asyncio

from brain import Brain, InMemoryStore


async def run() -> None:
    store = InMemoryStore()
    alice = Brain(store, subject="alice")
    bob = Brain(store, subject="bob")
    mallory = Brain(store, subject="mallory")

    # alice opens a governed space and admits bob as a writer
    await alice.create_space("room:psyc201")            # alice = admin
    await alice.add_member("room:psyc201", "bob", "writer")

    # member writes succeed
    a = await alice.remember({"text": "syllabus"}, subject="room:psyc201")
    b = await bob.remember({"text": "office hours moved"}, subject="room:psyc201")
    assert a.subject == "room:psyc201" and b.subject == "room:psyc201"

    # a non-member is rejected — the core hole the gap flagged
    rejected = False
    try:
        await mallory.remember({"text": "spam"}, subject="room:psyc201")
    except PermissionError:
        rejected = True
    assert rejected, "a non-member must not be able to write into the space"

    # only an admin may manage the roster
    not_admin = False
    try:
        await bob.add_member("room:psyc201", "mallory", "writer")   # bob is writer, not admin
    except PermissionError:
        not_admin = True
    assert not_admin, "a non-admin must not add members"

    # you cannot write into another user's PRIVATE scope (no membership exists)
    cant_target_user = False
    try:
        await mallory.remember({"text": "in your brain"}, subject="alice")
    except PermissionError:
        cant_target_user = True
    assert cant_target_user, "writing into another user's private scope must be refused"

    # removing a member revokes the write
    await alice.remove_member("room:psyc201", "bob")
    bob_revoked = False
    try:
        await bob.remember({"text": "after removal"}, subject="room:psyc201")
    except PermissionError:
        bob_revoked = True
    assert bob_revoked, "a removed member loses write access"

    # writing your OWN scope never needs membership
    own = await mallory.remember({"text": "my private note"})
    assert own.subject == "mallory"

    print("SHARED-WRITE OK — space writes gated by membership (non-member/non-admin "
          "rejected, removal revokes), private scopes unwritable by others")


if __name__ == "__main__":
    asyncio.run(run())
