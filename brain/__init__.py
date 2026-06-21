"""
neuroagi-core — a brain in three primitives.

    remember(...)        store ANY information
    recall(...)          read back what's still alive (forgetting is automatic)
    bus.register/invoke  plug in agents/skills; call them; be called by them
    brain.watch + tick   reach out proactively, not just react

    from brain import Brain, InMemoryStore
    b = Brain(InMemoryStore())
"""
from .core import Brain
from .memory import Memories, effective_salience
from .bus import Bus
from .store import Memory, Store, InMemoryStore, PostgresStore

__all__ = [
    "Brain", "Memories", "Bus",
    "Memory", "Store", "InMemoryStore", "PostgresStore",
    "effective_salience",
]
