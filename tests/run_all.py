"""
run_all.py — run every integration test in order. Zero dependencies.

    PYTHONPATH=. python tests/run_all.py      (or just `python tests/run_all.py`)

Each test injects simulated time and asserts end-to-end behavior. A failure
raises, so a clean run means every user-story scenario passed.
"""
import asyncio
import importlib
import os
import sys

# make both `brain` (repo root) and the test modules importable
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

TESTS = [
    "test_a1_temporal",          # temporal accumulation + decay-driven recall order
    "test_b1_isolation",         # multiple users, isolated private data
    "test_c1_shared_space",      # a shared space read/written by several users
    "test_c2_targeted_public",   # targeted (audience=[x]) + public (audience=[*]) sharing
    "test_d1_agent_bus",         # register agent, brain<->agent (invoke / ingest)
    "test_d2_proactive",         # proactive intervention on the heartbeat
    "test_security_multitenant", # cross-tenant idempotency + ownership + keyed ingest
    "test_e1_longitudinal",      # capstone: accumulate + share + decay + nudge
    "test_f1_ingress",           # multimodal envelope, ordered pump, deadletter
    "test_f2_semantic",          # fuzzy recall links paraphrases, decay respected
    "test_f3_hypothesis",        # needs mined from noise: evidence -> promotion
    "test_f4_policy",            # intervention gate: quiet/budget/cooldown/consent
    "test_g1_reflex",            # fast path: critical signals act at the ingress
    "test_g2_channel",           # outbound duplex: outbox queue, attach/flush, decay
    "test_g3_urgent_policy",     # urgency bypasses quiet/cooldown/budget, audited
    "test_g4_server_runtime",    # assembled server: WS full duplex (SKIPs w/o fastapi)
    # --- production hardening (GAP_ANALYSIS M1->M4) ---
    "test_channel_auth",         # M1: unified secret primitive + device handshake gate
    "test_authz_identity",       # P0-1: server binds authenticated subject, no self-report
    "test_multitenant_runtime",  # P0-2: one process, N users, isolated; multi-subject tick
    "test_shared_write_authz",   # P0-3: space membership gates writes to shared scopes
    "test_share_revocation",     # P0-4: targeted share revocable per-grantee
    "test_recall_scale",         # P1-1: semantic recall + store-side ANN + decay ranking
    "test_forgetting_scale",     # P1-2: materialised crossing time => set-based decay sweep
    "test_a2a_oauth_registry",   # P1-3: discovery registry + OAuth2 + rate-limit/trace
    "test_modal_perceivers",     # P2-1: ASR/vision models stay outside the kernel (bus.invoke)
    "test_derived_layers",       # P2-2: knowledge graph folded from memory, recomputable
    "test_field_consent",        # P2-3: field-level consent projects a memory to granted body keys
]


async def main() -> None:
    for name in TESTS:
        mod = importlib.import_module(name)
        await mod.run()
    print(f"\nALL {len(TESTS)} INTEGRATION TESTS PASSED ✓")


if __name__ == "__main__":
    asyncio.run(main())
