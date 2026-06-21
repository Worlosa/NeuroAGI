"""
CHANNEL AUTH / M1 — one credential primitive, and a device must hold its key.

Two things this pins:
  1. `verify_secret` is the single primitive both the inbound ingest-key check
     and the channel handshake reduce to: keyless = open, keyed = constant-time
     match, empty/wrong = rejected.
  2. `authorize_capability(store, "device:<id>", key)` is the WS handshake gate:
     a device registered WITH a minted key can only connect by presenting it;
     an unregistered device stays open (dev), a registered one rejects intruders.

These assertions fail on the pre-M1 code (no shared primitive, no channel gate).
"""
import asyncio

from brain import Brain, InMemoryStore
from brain.auth import authorize_capability, mint_secret, verify_secret


async def run() -> None:
    # 1) the primitive ------------------------------------------------------- #
    raw, key_hash = mint_secret()
    assert verify_secret(raw, key_hash), "the real key must verify"
    assert not verify_secret("wrong", key_hash), "a wrong key must fail"
    assert not verify_secret(None, key_hash), "a missing key must fail when one is required"
    assert verify_secret(None, None), "keyless capabilities stay open (no break)"
    assert verify_secret("anything", None), "keyless ignores a presented key"

    # 2) the channel handshake gate ----------------------------------------- #
    store = InMemoryStore()
    brain = Brain(store, subject="owner")

    # an unregistered device is open (single-tenant dev convenience)
    assert await authorize_capability(store, "device:unknown", None)

    # register a device WITH a minted key — now it is gated
    reg = await brain.bus.register("device:band", kind="local",
                                   handler=lambda a, x: None,
                                   manifest={"actions": {"say": {}}}, mint_key=True)
    band_key = reg["key"]
    assert await authorize_capability(store, "device:band", band_key), "right key connects"
    assert not await authorize_capability(store, "device:band", "forged"), "forged key rejected"
    assert not await authorize_capability(store, "device:band", None), "no key rejected"

    print("CHANNEL AUTH OK — unified secret primitive + device handshake gate "
          "(keyed device rejects forged/empty, keyless device stays open)")


if __name__ == "__main__":
    asyncio.run(run())
