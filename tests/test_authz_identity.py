"""
P0-1 IDENTITY — the authenticated subject is bound; a caller cannot self-report.

Before: server.ingest took `subject` straight from the request body, so anyone
could write into anyone's brain by naming them. Now the edge authenticates a
token to a subject, and `Brain.ingest` forces that owner scope — a self-reported
`subject` in the payload is ignored.

  * an ingest claiming subject="bob" through alice's brain lands under "alice"
  * TokenAuth resolves only known tokens; an unknown/empty token is nobody
  * the bearer header parser tolerates "Bearer x" and a bare token
"""
import asyncio

from brain import Brain, InMemoryStore
from brain.auth import TokenAuth, bearer


async def run() -> None:
    store = InMemoryStore()
    alice = Brain(store, subject="alice")

    # a payload that LIES about who it is — the bound owner wins
    r = await alice.ingest({"subject": "bob", "body": {"secret": "alice's"},
                            "source": "user"})
    m = await store.get(r["memory_id"])
    assert m.subject == "alice", f"ingest must bind the authenticated owner, got {m.subject}"

    # bob, authenticated as himself, cannot see it; alice can
    bob = Brain(store, subject="bob")
    assert await bob.recall() == [], "the forged subject must not leak to bob"
    assert len(await alice.recall()) == 1

    # token -> subject resolution
    auth = TokenAuth({"tok-alice": "alice", "tok-bob": "bob"})
    assert await auth.subject_for("tok-alice") == "alice"
    assert await auth.subject_for("tok-bob") == "bob"
    assert await auth.subject_for("tok-unknown") is None, "unknown token = nobody"
    assert await auth.subject_for(None) is None, "no token = nobody"

    # bearer header parsing
    assert bearer("Bearer tok-alice") == "tok-alice"
    assert bearer("tok-alice") == "tok-alice"
    assert bearer(None) is None

    print("IDENTITY OK — authenticated subject bound on ingest (self-reported "
          "subject ignored), token->subject resolution, bearer parsing")


if __name__ == "__main__":
    asyncio.run(run())
