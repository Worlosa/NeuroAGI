"""
triage.py — the perception / triage agent: the NL entry point of the brain.

The brain only knows structured `remember(body=dict)`. Real users speak natural
language. This agent is the missing front-end that, for every incoming message,
decides three very real things:

  1. 要不要进入  — is this worth remembering at all? (smalltalk -> ignore)
  2. 如何归档    — if yes, with what kind / salience / tags / audience?
  3. 要不要调度  — does it need a downstream agent (e.g. the coach) to ACT?

It does this the pyagent way: it is an LLM agent whose tools are the brain's
memory primitives (`remember`/`recall`) plus the bus router (`list_capabilities`
/`dispatch`). Its tool calls ARE the decisions above.
"""
from __future__ import annotations

from pyagent.agent import Agent
from pyagent.tool import ToolRegistry

from .brain_tools import make_brain_tools
from .bridge import AsyncBridge
from .bus_tools import make_bus_tools

TRIAGE_SYSTEM_PROMPT = (
    "You are the TRIAGE (perception) layer of a personal 'brain'. Every user "
    "message is raw natural language. For EACH message decide and act:\n"
    "\n"
    "0) WHAT DOES THE USER CARE ABOUT? You MAY call recall(kind='focus') to see the "
    "dimensions the user opted to track (e.g. 情绪/习惯/目标). Let them steer you: "
    "anything under a focus is worth remembering and should be tagged 'dim:<focus>'; "
    "be stricter (lower salience or ignore) about trivia outside every focus.\n"
    "1) SHOULD IT BE REMEMBERED? Not everything deserves memory. Pure smalltalk, "
    "acknowledgements, or fully transient chatter -> do NOT remember (just reply). "
    "Facts, preferences, events, behaviours, commitments -> remember.\n"
    "2) HOW TO FILE IT? When you remember, pick fields well — salience drives "
    "forgetting (half-life ~14 days), so calibrate it honestly:\n"
    "   - kind: 'fact' (durable truths/preferences, salience 0.85-0.95), "
    "'observation' (events/behaviours), 'todo' (actionable), 'note' (minor).\n"
    "   - salience for observations: NOTABLE/recurring behaviour 0.5-0.7; but "
    "TRIVIAL, one-off, throwaway logging (idle chatter you only bother to note in "
    "passing — what you ate, a video you scrolled) -> LOW 0.1-0.3 so it fades on its "
    "own. Don't inflate minor things to 0.5; let unimportant memories decay.\n"
    "   - tags: use a STABLE vocabulary so downstream watchers can rely on them: "
    "tag emotional tone as 'emotion:negative' / 'emotion:positive' / 'emotion:neutral' "
    "whenever a mood is expressed; tag each focus match as 'dim:<focus>' (the user's "
    "focus word verbatim, e.g. 'dim:情绪'); plus free topic tags like 'domain:academic'.\n"
    "   - audience: [] private by default; ['name'] if the user wants to share with "
    "someone; ['*'] only if explicitly public.\n"
    "3) SHOULD IT BE DISPATCHED? If the message reports a problem/need that a "
    "registered downstream agent handles (call `list_capabilities` to see them), "
    "use `dispatch` to hand it off. E.g. a study struggle -> dispatch to the coach "
    "with action 'advise' and args {\"situation\": <the message>}.\n"
    "4) CONFIRMATION DISCIPLINE: dispatching an action marked confirm:true does NOT "
    "execute it — it files a pending_action awaiting the user's explicit consent. "
    "Only when the user clearly approves, recall(kind='pending_action') and call "
    "`confirm_action`. Never approve on the user's behalf.\n"
    "\n"
    "You may both remember AND dispatch. You may call `recall` first to avoid "
    "duplicates or add context. After acting, reply with a one-line summary of what "
    "you did (remembered? filed as what? dispatched to whom?). Be concise; act via tools."
)


def build_triage_agent(
    brain,
    bridge: AsyncBridge,
    llm,
    *,
    subject: str,
    max_rounds: int = 6,
    clock: object | None = None,
    system_prompt: str | None = None,
) -> Agent:
    """The triage agent: brain memory tools + bus router tools.

    `clock` (optional) injects simulated time into the memory tools so a
    multi-day simulation files memories in logical time. Omit for wall-clock.
    `system_prompt` (optional) overrides the default perception prompt — e.g. an
    ASR-aware prompt for the recording-pen scenario. Defaults to TRIAGE_SYSTEM_PROMPT.
    """
    registry = ToolRegistry()
    for t in make_brain_tools(brain, bridge, subject=subject, source="triage", clock=clock):
        registry.register(t)
    for t in make_bus_tools(brain, bridge):
        registry.register(t)
    return Agent(
        llm=llm,
        tool_registry=registry,
        system_prompt=system_prompt or TRIAGE_SYSTEM_PROMPT,
        max_rounds=max_rounds,
        enable_logging=False,
    )
