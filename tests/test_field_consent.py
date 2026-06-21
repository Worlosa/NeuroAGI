"""
P2-3 FIELD-LEVEL CONSENT — share ONE field of a memory, not the whole row.

P0-4 made a share revocable, but its unit was the whole memory: granting the
plumber your address also handed them your phone and SSN if they lived in the
same body. Real consent is finer — "the plumber may see my ADDRESS; the doctor
may see my NAME and PHONE; my spouse sees everything." A grant already carries an
optional `fields` list; this wires it through recall as a PROJECTION:

  * a grantee reached ONLY through a field-scoped grant sees a COPY of the body
    trimmed to the granted keys — the withheld fields never leave the store.
  * `fields=None` shares the whole body (unchanged from P0-4); `fields=[]` shares
    existence only (empty body).
  * the OWNER (and audience/public readers) always see the full body.
  * projection is READ-ONLY: recall reinforcement bumps last_seen via store.touch,
    so a trimmed view is never written back over the real memory.
  * revoking a field grant removes the grantee entirely (P0-4 still holds).
"""
import asyncio

from brain import Brain, InMemoryStore
from _util import NOW, at


async def run() -> None:
    store = InMemoryStore()
    alice = Brain(store, subject="alice")
    plumber = Brain(store, subject="plumber")
    doctor = Brain(store, subject="doctor")
    spouse = Brain(store, subject="spouse")

    card = await alice.remember(
        {"name": "Alice", "phone": "555-0100", "address": "12 Cortex Ln",
         "ssn": "078-05-1120"},
        kind="contact", salience=0.9, happened_at=NOW)
    await at(store, card, NOW)

    # field-scoped grants: each grantee gets only what consent allows
    await alice.share(card.id, "plumber", fields=["address"])
    await alice.share(card.id, "doctor", fields=["name", "phone"])
    await alice.share(card.id, "spouse")                       # fields=None -> whole body

    def seen(brain_recall):
        rows = brain_recall
        assert len(rows) == 1, f"expected exactly the shared card, got {len(rows)}"
        return rows[0].body

    p_body = seen(await plumber.recall(t=NOW))
    assert p_body == {"address": "12 Cortex Ln"}, p_body
    assert "phone" not in p_body and "ssn" not in p_body, "withheld fields must not leak"

    d_body = seen(await doctor.recall(t=NOW))
    assert d_body == {"name": "Alice", "phone": "555-0100"}, d_body
    assert "address" not in d_body and "ssn" not in d_body, "doctor sees only name+phone"

    s_body = seen(await spouse.recall(t=NOW))
    assert s_body == card.body, "a field-less grant shares the WHOLE body"
    assert s_body["ssn"] == "078-05-1120"

    # the OWNER always sees everything, untouched by anyone's projection
    owner_body = seen(await alice.recall(t=NOW))
    assert owner_body == {"name": "Alice", "phone": "555-0100",
                          "address": "12 Cortex Ln", "ssn": "078-05-1120"}

    # projection is READ-ONLY: the plumber's trimmed recall (reinforce on by
    # default) must NOT have overwritten the stored body with its 1-field view.
    stored = await store.get(card.id)
    assert set(stored.body) == {"name", "phone", "address", "ssn"}, \
        "a projected recall view must never be written back over the real memory"
    assert stored.last_seen_at == NOW                          # touched, not corrupted

    # mutating a returned view cannot reach the store either (it's a copy)
    p_body["address"] = "tampered"
    assert (await store.get(card.id)).body["address"] == "12 Cortex Ln"

    # narrowest possible consent: existence only, no body fields
    note = await alice.remember({"diagnosis": "private", "visible": "ok"},
                                kind="contact", salience=0.9, happened_at=NOW)
    await at(store, note, NOW)
    await alice.share(note.id, "doctor", fields=[])
    d_rows = await doctor.recall(kind="contact", t=NOW)
    shared_note = next(m for m in d_rows if m.id == note.id)
    assert shared_note.body == {}, "fields=[] shares existence (kind/tags), no body"

    # revocation still cuts the whole grant (P0-4 preserved)
    await alice.revoke(card.id, "plumber")
    assert await plumber.recall(t=NOW) == [], "revoked grantee loses access entirely"
    d_card = next(m for m in await doctor.recall(kind="contact", t=NOW) if m.id == card.id)
    assert d_card.body == {"name": "Alice", "phone": "555-0100"}, "doctor's view untouched"
    assert seen(await spouse.recall(t=NOW)) == card.body         # spouse still sees all

    print("FIELD-CONSENT OK — a grant projects a memory to its consented body "
          "fields (withheld fields never leave the store), fields=None shares the "
          "whole body, owner sees all, projected views are read-only copies, "
          "revocation still cuts the whole grant")


if __name__ == "__main__":
    asyncio.run(run())
