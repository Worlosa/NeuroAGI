"""
pyagent integration — WIRING regression test (an assertion, not a user story).

User STORIES live in examples/ as runnable, narrated scenarios — the human-facing
version of this is examples/story_d1_coach.py. THIS file is a narrow, deterministic
assertion that the adapters are wired correctly: no network, no wall clock, a
scripted FakeLLM in place of a real model so it's reproducible in CI.

It asserts the end-to-end path:

  natural-language message
    -> triage agent decides: remember (observation) AND dispatch to coach
       -> coach subagent (real Agent loop) recalls history, then remembers advice
          back into the brain (kind='intent', source='coach')
  -> final recall surfaces BOTH the triage observation and the coach's advice,
     and an unknown capability is still rejected (gate intact).

Run: python tests/test_pyagent_wiring.py
"""
import json
import os
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
NEURO_ROOT = os.path.dirname(HERE)
PYAGENT_ROOT = os.environ.get("PYAGENT_ROOT", "/Users/bytedance/workspace/pyagent")
for p in (NEURO_ROOT, PYAGENT_ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

from brain import Brain, InMemoryStore  # noqa: E402

from integrations.pyagent import (  # noqa: E402
    AsyncBridge,
    build_triage_agent,
    register_coach,
)


class FakeLLM:
    """A scripted, thread-safe stand-in for pyagent.llm.LLMClient."""

    model = "fake-deterministic"

    def __init__(self) -> None:
        self._n = 0
        self._lock = threading.Lock()

    def _id(self) -> str:
        with self._lock:
            self._n += 1
            return f"call_{self._n}"

    def _result(self, content, calls):
        oa = [
            {"id": c["id"], "type": "function",
             "function": {"name": c["name"], "arguments": c["arguments"]}}
            for c in calls
        ]
        msg = {"role": "assistant", "content": content}
        if oa:
            msg["tool_calls"] = oa
        return {
            "assistant_message": msg,
            "content": content,
            "tool_calls": calls,
            "finish_reason": "tool_calls" if calls else "stop",
            "usage": None,
            "timing": {"duration_first_token": 0.0, "duration_total": 0.0},
        }

    def stream_chat(self, messages, tools=None, **kw):
        system = messages[0]["content"]
        user_msg = next((m["content"] for m in messages if m["role"] == "user"), "")
        tool_turns = sum(1 for m in messages if m.get("role") == "tool")

        # ---- TRIAGE agent ------------------------------------------------- #
        if "TRIAGE" in system:
            if tool_turns == 0:
                return self._result(
                    "记一条学业观察，并转交学习教练处理。",
                    [
                        {"id": self._id(), "name": "remember", "arguments": json.dumps(
                            {"text": user_msg, "kind": "observation",
                             "salience": 0.6, "tags": ["domain:academic"]},
                            ensure_ascii=False)},
                        {"id": self._id(), "name": "dispatch", "arguments": json.dumps(
                            {"capability": "coach", "action": "advise",
                             "args": {"situation": user_msg}}, ensure_ascii=False)},
                    ],
                )
            return self._result("已记录为 observation，并已转交 coach。", [])

        # ---- COACH subagent ----------------------------------------------- #
        if "study coach" in system:
            if tool_turns == 0:
                return self._result(
                    "先看看这位学生的历史。",
                    [{"id": self._id(), "name": "recall",
                      "arguments": json.dumps({"limit": 10})}],
                )
            if tool_turns == 1:
                return self._result(
                    "记录一条可执行建议。",
                    [{"id": self._id(), "name": "remember", "arguments": json.dumps(
                        {"text": "建议：每天固定 25 分钟数学番茄钟，先挑最简单的一题找回状态。",
                         "kind": "intent", "salience": 0.7,
                         "tags": ["domain:academic", "coach"]}, ensure_ascii=False)}],
                )
            return self._result("建议已记录：每天 25 分钟数学番茄钟，从最简单的题开始。", [])

        return self._result("ok", [])


def run() -> None:
    bridge = AsyncBridge()
    brain = Brain(InMemoryStore(), subject="vincent")
    llm = FakeLLM()

    reg = register_coach(brain, bridge, llm, subject="vincent")
    assert "key" in reg, "coach capability should mint a scoped key"
    caps = {c["name"]: c for c in bridge.run(brain.bus.capabilities())}
    assert "coach" in caps and caps["coach"]["status"] == "active"

    triage = build_triage_agent(brain, bridge, llm, subject="vincent")
    msg = "这周数学课我老走神，作业也没怎么做，有点焦虑。"
    out = triage.run(msg)
    assert out.content, "triage should produce a summary"

    rows = bridge.run(brain.recall(limit=50, reinforce_on_recall=False))
    by_source: dict[str, list] = {}
    for m in rows:
        by_source.setdefault(m.source, []).append(m)

    # triage filed the NL message as an observation
    triage_mem = [m for m in rows if m.source == "triage"]
    assert triage_mem, "triage must have remembered the message"
    assert triage_mem[0].kind == "observation"
    assert "domain:academic" in triage_mem[0].tags

    # the coach (a real Agent over the bus) ingested advice back in
    coach_mem = [m for m in rows if m.source == "coach"]
    assert coach_mem, "coach must have written advice back into the brain"
    assert coach_mem[0].kind == "intent"
    assert "番茄钟" in coach_mem[0].body["text"]

    # unknown capability still rejected (gate intact)
    try:
        bridge.run(brain.bus.invoke("ghost", "x"))
        assert False, "invoking an unknown capability must raise"
    except KeyError:
        pass

    bridge.close()
    print("WIRING OK — NL triage -> remember + dispatch -> real coach subagent "
          "-> ingest back; bus bidirectional & gated")


if __name__ == "__main__":
    run()
