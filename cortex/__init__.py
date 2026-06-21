"""
cortex — zero-dependency DERIVED layers on top of the brain kernel.

The kernel (brain/) stays five files: remember / recall / bus / tick. README
promises that "thick" intelligence grows ABOVE recall as derived layers that
never touch the kernel. This package is where those layers live — pure
additions built only from memories + watchers + the bus:

    ingress.py     the multimodal front door: ONE envelope for ASR / vision /
                   sensors / any future hardware; per-modality perceivers;
                   chronological inbox pump with retry + deadletter.
    semantic.py    fuzzy recall over noisy input (pluggable embedder; ships a
                   deterministic zero-dep char-ngram hasher).
    hypothesis.py  mine user NEEDS from noise, gradually: candidate hypotheses
                   accumulate evidence and are promoted into focus dimensions
                   or proactive confirmation.
    graph.py       the "thick intelligence" derived layer: a knowledge graph
                   folded PURELY from memories (relations they carry), recomputable
                   from the stream and never written back into the kernel.
    policy.py      the intervention gate: quiet hours / daily budget /
                   importance / cooldown for every user-facing proactive call;
                   importance >= urgent_at bypasses all three (emergencies).
    scheduler.py   run kind="schedule" entries when due (mechanics live here;
                   integrations/pyagent/runtime.py wraps them for sync hosts).
    reflex.py      the FAST path: deterministic rules evaluated AT the ingress
                   (milliseconds, no tick, no LLM) for critical signals.
    channel.py     the outbound half of full duplex: kind="outbox" utterances +
                   a live-connection registry; direct reply = one say() / one
                   bus.invoke("channel:<device>", "say", ...).

Everything here is importable with the stdlib alone — a sensor gateway must
not need an LLM framework. LLM-powered variants of these layers (triage
perceiver, sleep induction) live in integrations/pyagent and plug into the
same hooks.
"""
from .ingress import (
    Ingress,
    agent_perceiver,
    archive_perceiver,
    file_memory,
    ingest_signal,
    make_sensor_perceiver,
)
from .semantic import HashEmbedder, SemanticIndex, cosine, semantic_recall
from .hypothesis import HypothesisEngine
from .graph import Graph, WorldModel, relations_from_body
from .policy import PolicyGate, confirm_pending, file_pending_action
from .scheduler import install_scheduler, schedule
from .reflex import Reflex
from .channel import Channels, file_outbox

__all__ = [
    "Reflex",
    "Channels",
    "file_outbox",
    "Ingress",
    "ingest_signal",
    "file_memory",
    "archive_perceiver",
    "agent_perceiver",
    "make_sensor_perceiver",
    "HashEmbedder",
    "SemanticIndex",
    "cosine",
    "semantic_recall",
    "HypothesisEngine",
    "Graph",
    "WorldModel",
    "relations_from_body",
    "PolicyGate",
    "file_pending_action",
    "confirm_pending",
    "install_scheduler",
    "schedule",
]
