"""
integrations.pyagent — wire neuroagi-core (memory + bus) to pyagent (LLM + tools).

The two projects are complementary halves of one agent system:
  - neuroagi-core: long-term decaying memory + bidirectional capability bus + heartbeat
  - pyagent:       the ReAct reasoning loop + tools + subagents

This package provides the small adapters that compose them:

  AsyncBridge              run the async brain from sync pyagent code (one bg loop)
  make_brain_tools         adapter A: brain remember/recall/forget/reinforce -> pyagent Tools
  make_bus_tools           the bus router (list_capabilities / dispatch) as Tools
  register_agent_capability adapter B: a pyagent Agent -> a brain bus capability
  build_triage_agent       the NL perception/triage front-end
  register_coach           the study-coach subagent (replaces the d1 echo stub)
  load_llm                 build an LLMClient from pyagent's config.yaml
"""
from .bridge import AsyncBridge
from .brain_tools import make_brain_tools
from .bus_tools import make_bus_tools
from .agent_capability import register_agent_capability
from .triage import build_triage_agent
from .coach import register_coach
from .consolidate import sleep_consolidate, install_reflection
from .runtime import (
    install_triage_watcher,
    install_scheduler,
    make_triage_perceiver,
    schedule,
    register_sleep_capability,
)
from .focus import FOCUS_MENU, set_focus, active_foci
from .induction import make_sleep_induction
from .llm_config import load_llm

__all__ = [
    "AsyncBridge",
    "make_brain_tools",
    "make_bus_tools",
    "register_agent_capability",
    "build_triage_agent",
    "register_coach",
    "sleep_consolidate",
    "install_reflection",
    "install_triage_watcher",
    "install_scheduler",
    "make_triage_perceiver",
    "make_sleep_induction",
    "schedule",
    "register_sleep_capability",
    "FOCUS_MENU",
    "set_focus",
    "active_foci",
    "load_llm",
]
