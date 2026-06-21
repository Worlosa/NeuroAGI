"""
auth.py — one credential primitive for the whole brain.

Before this module, two unrelated-looking checks lived in different shapes:

  * bus.ingest verified a minted *capability key* so an inbound agent could not
    be impersonated (anyone who knew a registered agent's name could push AS it).
  * a2a invoke carried a *bearer token* in the capability manifest so WE could
    authenticate outbound to a partner agent.
  * the WS channel accepted ANY device — no handshake at all.

All three reduce to the same sentence: *a capability MAY hold a secret; a
presented secret must match it in constant time.* That sentence is `verify_secret`.

On top of that one primitive sits identity at the server boundary (`Authenticator`):
the network edge decides WHO a request is (a `subject`), and the caller may no
longer self-report it. Dev keeps working through `OpenAuth` (binds a fixed
owner); real deployments swap in `TokenAuth` (per-user tokens) or any object
implementing the one-method protocol — e.g. an OIDC/JWT verifier.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Optional, Protocol, runtime_checkable


# --------------------------------------------------------------------------- #
# the one primitive: a capability may carry a secret
# --------------------------------------------------------------------------- #
def mint_secret() -> tuple[str, str]:
    """Return (raw_key, key_hash). The raw key is shown to the holder once."""
    raw = secrets.token_urlsafe(24)
    return raw, hash_secret(raw)


def hash_secret(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def verify_secret(presented: Optional[str], key_hash: Optional[str]) -> bool:
    """True iff the holder requires no secret, or the presented one matches.

    Constant-time compare so a caller cannot probe the hash byte by byte.
    A capability with no `key_hash` is open (unchanged behaviour for keyless
    sources); a capability WITH one rejects an empty/wrong presentation.
    """
    if not key_hash:
        return True
    if not presented:
        return False
    return hmac.compare_digest(hash_secret(presented), key_hash)


async def authorize_capability(store, name: str, presented: Optional[str]) -> bool:
    """Look up capability `name` and verify a presented secret against it.

    Used by inbound ingest (agent push) and by the channel handshake. Unknown
    capabilities are treated as keyless (open) — registration, not this check,
    is what scopes who exists.
    """
    cap = await store.get_capability(name)
    key_hash = cap.get("key_hash") if cap else None
    return verify_secret(presented, key_hash)


# --------------------------------------------------------------------------- #
# identity at the server boundary: who is this request?
# --------------------------------------------------------------------------- #
@runtime_checkable
class Authenticator(Protocol):
    async def subject_for(self, token: Optional[str]) -> Optional[str]:
        """Resolve a bearer token to a subject id, or None if unauthenticated."""
        ...


class OpenAuth:
    """Dev / single-tenant: every request is the same owner, token ignored.

    This preserves the original single-subject behaviour so nothing breaks when
    auth is not configured. NEVER use in a multi-user deployment.
    """

    def __init__(self, subject: str = "owner") -> None:
        self.subject = subject

    async def subject_for(self, token: Optional[str]) -> Optional[str]:
        return self.subject


class TokenAuth:
    """Static per-user bearer tokens: {token: subject}. The minimal real auth.

    Tokens are compared in constant time. Swap this for an OIDC/JWT verifier
    (same one-method protocol) in production; the server boundary doesn't care
    which implementation resolves the subject.
    """

    def __init__(self, tokens: dict[str, str]) -> None:
        # store hashes so the map isn't a plaintext credential dump in memory
        self._by_hash = {hash_secret(t): s for t, s in tokens.items()}

    async def subject_for(self, token: Optional[str]) -> Optional[str]:
        if not token:
            return None
        return self._by_hash.get(hash_secret(token))


def bearer(authorization: Optional[str]) -> Optional[str]:
    """Pull the token out of an `Authorization: Bearer <token>` header value."""
    if not authorization:
        return None
    parts = authorization.split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return authorization.strip() or None
