"""
P0-4 SHARE REVOCATION — a share you can take back.

The legacy `audience=[...]` array is write-once: once you address a memory to
someone, you can never un-address it (the value is baked into the row). A real
brain needs revocable sharing — "I shared my address with the plumber; the job's
done; cut their access" — without disturbing everyone ELSE who could see it.

  * owner shares one private memory with bob AND carol -> both can recall it
  * owner revokes bob -> bob no longer recalls it, carol is UNAFFECTED
  * a mere reader cannot re-share a memory they don't own
  * revoking is idempotent / a non-grantee revoke is a no-op
"""
import asyncio

from brain import Brain, InMemoryStore
from _util import NOW, at, texts


async def run() -> None:
    store = InMemoryStore()
    alice = Brain(store, subject="alice")
    bob = Brain(store, subject="bob")
    carol = Brain(store, subject="carol")

    secret = await alice.remember({"text": "gate code 4417"}, salience=0.9,
                                  happened_at=NOW)
    await at(store, secret, NOW)

    # before sharing: it's alice's alone
    assert "gate code 4417" not in texts(await bob.recall(t=NOW))
    assert "gate code 4417" not in texts(await carol.recall(t=NOW))

    # alice shares the one memory with BOTH bob and carol
    assert await alice.share(secret.id, "bob") is not None
    assert await alice.share(secret.id, "carol") is not None
    assert "gate code 4417" in texts(await bob.recall(t=NOW))
    assert "gate code 4417" in texts(await carol.recall(t=NOW))

    # a non-owner cannot re-share what they merely read
    assert await bob.share(secret.id, "mallory") is None
    assert "gate code 4417" not in texts(await Brain(store, subject="mallory").recall(t=NOW))

    # alice revokes BOB only — carol is untouched
    assert await alice.revoke(secret.id, "bob") is not None
    assert "gate code 4417" not in texts(await bob.recall(t=NOW)), \
        "revoked grantee must lose access"
    assert "gate code 4417" in texts(await carol.recall(t=NOW)), \
        "an unrelated grantee must NOT be affected by another's revocation"

    # owner still sees their own memory throughout
    assert "gate code 4417" in texts(await alice.recall(t=NOW))

    # a non-owner cannot revoke either; revoking a non-grantee is a harmless no-op
    assert await carol.revoke(secret.id, "carol") is None     # carol doesn't own it
    assert "gate code 4417" in texts(await carol.recall(t=NOW))
    await alice.revoke(secret.id, "nobody")                   # no grant: no-op, no raise

    print("SHARE-REVOCATION OK — grant is revocable per-grantee; revoking one "
          "leaves other readers untouched; only the owner may share/revoke")


if __name__ == "__main__":
    asyncio.run(run())
