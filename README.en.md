# neuroagi-core

<p align="right"><b>English</b> · <a href="./README.md">简体中文</a></p>

> One brain, only three primitives.

```
remember(...)   store any information
recall(...)     read back the information that's still "alive" (forgetting is automatic)
bus             plug in agents/skills; invoke them; be fed by them; and intervene proactively
```

---

## Design philosophy (in one sentence)

> **Brain = an append-only memory stream (store anything) + decay-based recall (natural forgetting) + a bidirectional capability bus (agent/skill plugins that can intervene proactively).**

The whole core is 5 files, 2 tables, and zero dependencies at its heart. Everything else (todos, reminders, arbitrary agents) is just hanging a capability on the bus — the core never changes.

---

## Why these three primitives

| Need | How it's met | Where |
|---|---|---|
| **Store any information** | One `memory` table; `body` is JSONB, so anything fits | `store.py` / `schema.sql` |
| **Able to forget** | `salience × time decay`; recall reinforces (use it or lose it); below threshold it's forgotten (audit trail kept) | `memory.py` |
| **Wire up todos and human capabilities** | A todo is just a memory of `kind="todo"` + a capability; every other capability copies this template | `capabilities/todo.py` |
| **Register and schedule agents** | `bus.register(...)`, a capability registry | `bus.py` |
| **Connect any agent** | Three lightweight transports: `local` / `http` / `mcp` | `bus.py` / `mcp_server.py` |
| **Bidirectional + proactive intervention** | `invoke` (brain→agent) + `ingest` (agent→brain) + `watch`/`tick` (heartbeat acts on its own) | `bus.py` / `core.py` |
| **Minimal** | Zero-dependency core; the in-memory build runs end-to-end with `python examples/quickstart.py` | everything |

Forgetting is a deterministic function of time — no LLM required:

```
effective(m, t) = m.salience × exp(-λ · days since last seen)     # half-life defaults to 14 days
```

---

## Design rationale: three bets

The entire design is three conscious trade-offs. Understand these three and you understand why it can be "minimal yet highly extensible."

**Bet 1: everything is a memory; there is only one table.**
We don't open separate tables for todos, notes, signals, and intentions; they're the same thing with a different `kind` and a different `body` (JSONB).
- Upside: adding any new information type = changing the `kind`, with **zero schema change**. "Store any information" holds by construction.
- Cost: heavily structured queries lean on JSONB / tags rather than dedicated columns. At the scale of a "personal brain," that cost is negligible.

**Bet 2: forgetting is the default behavior, not an extra feature.**
Traditional databases default to "keep forever," and you must work hard to add TTL/cleanup. The brain is the opposite: **forget by default, work to remember**.
- `salience × time decay` + "recall reinforces" (using it extends its life) → the frequently used naturally sharpens, the unused fades on its own.
- This turns "data bloat" from a problem you must govern into an intrinsic property of the system. Forgotten memories are soft-deleted (a `forgotten_at` is kept) for audit / undo.

**Bet 3: capabilities are plugins, and the direction is bidirectional.**
The brain has no built-in concrete features (even todos are plugins). A capability is just `{name, transport, manifest}`, and three transports (`local`/`http`/`mcp`) cover everything from "an in-process function" to "an arbitrary remote agent."
- **Bidirectionality** is the key: `invoke` (brain→agent) lets the brain schedule others; `ingest` (agent→brain) lets others feed the brain; the `watch`/`tick` heartbeat lets the brain **act on its own when no one is asking** (proactive intervention).
- That's why it isn't a "passive Q&A memory store" but a brain that can orchestrate an ecosystem and proactively get things done.

**Layering: thin kernel, thick intelligence.**
`remember/recall/bus` is an unchanging thin kernel. The "thick intelligence" — world models, knowledge graphs, causal/predictive reasoning — is a **derived layer** on top of recall: always a pure function of the memory stream, fully recomputable, and if it breaks it never pollutes the memories. **Get this kernel first, then let the intelligence layer grow on top while the kernel stays fixed.**

**Explicit non-goals (given up for "minimal"):** no general-purpose relational database, no strongly-consistent distributed system, no LLM stuffed into the kernel, no complex permission matrix. These are either the derived layer's job or added via plugins.

---

## Multi-user and sharing

The same kernel naturally supports multiple users and "continuous accumulation over time," plus a newly added, minimal sharing primitive.

- **Every memory has a `subject` (scope)** — it can be a user, or a "shared space."
- **Multi-user isolation**: different `subject`s can't see each other. `recall` only returns scopes you're allowed to read.
- **Temporal accumulation**: memories carry `happened_at`/`last_seen_at`; as time advances → old memories decay → `recall` results change over time and drop below threshold to be forgotten.
- **Three ways to share** (all relying only on the two fields `subject` + `audience`):

```python
# 1) Shared space: multiple users read/write the same space
alice = Brain(store, subject="alice", reads=["team:acme"])   # can read self + team space
await alice.remember({"note": "Q3 计划"}, subject="team:acme")  # write into the team space
bob   = Brain(store, subject="bob",   reads=["team:acme"])     # bob can read it too

# 2) Targeted share: share one specific memory with one person
await alice.remember({"note": "给 bob 看"}, audience=["bob"])   # only bob can additionally read

# 3) Public: audience=["*"] anyone can read
await alice.remember({"note": "公告"}, audience=["*"])
```

The visibility rule for `recall(scopes)` is a single sentence: **`memory.subject ∈ your scopes` OR `memory.audience intersects your scopes`**. A shared space's memories decay by the space; recall by any reader extends their life (shared memories "stay alive as long as someone uses them").

---

## 30-second start (zero dependencies)

```bash
python examples/quickstart.py
```

It demonstrates, in order: store any information → let a trivial memory decay and be forgotten → register an agent → the brain invokes it → the agent feeds a signal back → **a due todo makes the brain proactively notify** (proactive intervention, not passive response).

---

## Architecture

```
   agents / skills ──register──▶ ┌─────────┐
                    ◀── invoke ──│   bus   │   brain → agent (invoke / proactive intervention)
                    ── ingest ──▶└────┬────┘   agent → brain (feed signals)
                                      ▼
                              ┌──────────────┐
                              │  memory log  │  store anything (append-only)
                              └──────┬───────┘
                                     │ decay / forget
                                     ▼
                              ┌──────────────┐
   proactive ◀── invoke agent ──│ watch / tick │  heartbeat: forget first, then let watchers inspect memory and act
                              └──────────────┘
```

The derived models (world model, knowledge graph, causal/predictive) are an **optional layer** on top of recall — always a pure function of the memory stream, fully recomputable — so even if a derivation breaks it won't pollute the memories. Get this minimal kernel first, then grow on top.

> **A typical derived layer: an LLM-incrementally-maintained wiki.** "Feed in raw material → the LLM reads, distills, and integrates it into a continuously maintained, interlinked markdown knowledge base (entity pages / concept pages / synthesis pages), instead of RAG-ing from scratch on every query" — this is exactly the derived layer: **raw sources = the memory stream, the wiki = a synthesis on top of recall, the whole wiki is a pure function of the memory stream and recomputable**. Its `ingest` (read source → archive → update cross-references) corresponds to the **triage (perception/triage) agent** in `integrations/pyagent` below; its `lint` (find contradictions / staleness / orphan pages) is naturally a `watch`/heartbeat capability. What we fuse is **the idea**, not stuffing tools like Obsidian/search engines into the zero-dependency kernel.

---

## Wire up an agent (pick one of three)

```python
# 1) Local skill (same process)
await brain.bus.register("notify", kind="local", handler=my_async_handler,
                         manifest={"actions": {"send": {}}})

# 2) Any HTTP agent: it only needs to expose POST {endpoint}/invoke  body={action,args}
await brain.bus.register("my-agent", kind="http",
                         endpoint="https://my-agent.example.com",
                         manifest={"actions": {...}}, mint_key=True)

# 3) MCP (bidirectional, a real protocol): register any standard MCP server; the brain calls its tool over the MCP protocol
await brain.bus.register("calendar", kind="mcp",
                         endpoint="https://cal.example.com/mcp",
                         manifest={"actions": {"create_event": {}}})
#    invoke("calendar", "create_event", {...}) == a tools/call to that server
#    Reverse: the brain itself is also a standard MCP server → python -m brain.mcp_server
```

The brain invokes it: `await brain.bus.invoke("my-agent", "do_thing", {...})`
It feeds the brain: `POST /ingest` or MCP `remember(...)`.

## Proactive intervention (the key to bidirectionality)

```python
@brain.watch
async def remind(b):                       # runs on every heartbeat
    for m in await b.recall(kind="todo"):
        if due(m) and not m.body["done"]:
            await b.bus.invoke("notify", "send", {"text": m.body["title"]})
```

The heartbeat `tick()` = forget first, then let every watcher inspect memory and `invoke` agents as needed — the brain acts on its own even when no one is asking.

> Route user-facing proactive interjections through the **policy gate** (`cortex.PolicyGate`, see the next section): the watcher decides **whether it should speak**,
> the gate decides **whether it may speak right now** (auto-defer during quiet hours, daily budget, per-peer cooldown, importance threshold).
> Proactive interjection is the trust lifeline of products like this; it can't rely on every watcher self-policing.

---

## Multimodal input + derived layer (`cortex/`, zero dependencies)

The ASR voice recorder is just the first kind of hardware; vision, health sensors, etc. all go through **the same pipeline**. `cortex/` is the zero-dependency derived layer on top of the kernel (the landing spot for the "thick intelligence on top of recall" the README has promised all along) — connecting sensors needs no LLM framework:

```
hardware signal ──ingest_signal──▶ inbox(envelope) ──tick──▶ route to perceiver by modality ──▶ distill into memory / drop noise
                                                  │ bounded retry on failure → deadletter (poison pills don't jam the pipeline)
   ┌──────────────────────────────────────────────┘
   ▼
hypothesis layer: repeated/similar signals → cluster into a "need hypothesis" → evidence accrues, confidence ramps → promote past threshold
   ▼                                                (becomes focus / proactively confirms with the user; wrong guesses naturally decay away)
policy gate: defer during quiet hours (reuse the schedule contract; the scheduler re-enters the gate the next day), daily budget, cooldown, importance
```

**The ingress envelope** (the only contract between hardware and the brain; a new device = register one perceiver, nothing else moves):

```python
await ingest_signal(brain, modality="asr",       device="recorder", text="...", speaker="vincent",
                    session="s1", confidence=0.82, t=...)
await ingest_signal(brain, modality="vision",    device="glasses",  text="白板:Q3 OKR")
await ingest_signal(brain, modality="sensor:hr", device="band",     data={"hr": 102})

ing = Ingress(brain);  ing.register("asr", my_asr_perceiver)        # LLM triage or scripted rules
ing.register("sensor", make_sensor_perceiver(threshold_rule))       # most sensors just need a threshold rule
ing.install()                                                       # unregistered modalities → deadletter, nothing lost
```

**Mine needs out of the noise** (`hypothesis.py`, a generalization of the reflection streak):

```python
engine = HypothesisEngine(brain)                  # clustering: repetition is signal; semantics link the same thing said different ways
engine.rule("emotion:negative", "情绪持续低落,需要关怀", dimension="情绪")   # a tag streak = deterministic evidence
engine.install()                                  # promotion mints a focus by default; wrong guesses don't revive after resolve(accept=False)
```

The semantic layer `semantic.py` defaults to a zero-dependency character n-gram hash (deterministic, enough to link "想换工作/换工作的念头"). For true synonymy (跳槽↔换工作), swap in any object with `.embed(text)->list[float]` — the protocol has only this one method. The LLM versions of perception and induction live in `integrations/pyagent` (`make_triage_perceiver`/`make_sleep_induction`), in the same slot.

```bash
python examples/multimodal_life.py   # run the full chain zero-dependency: three devices → modeling → quiet-hour defer → speak up next day
```

---

## Full duplex: real-time reflex + outbound voice channel (`cortex/`, zero dependencies)

The multimodal envelope solves "arbitrary information flowing in"; full duplex fills in the other two pieces: **don't wait for the heartbeat at critical moments**, and **the brain can speak up anytime**. A heart rate of 178 can't wait for the next beat 30 seconds later, and a deferred bit of caring still needs a place to be voiced.

```
            uplink (envelope ingest)                     downlink (outbox say)
device ━━ WS /channel/{device} ━━▶ reflex fast path (ms, zero LLM) ─┐ urgent ≥ 0.95
   │                               │same signal still lands in inbox │ bypass quiet/cooldown/budget
   │                               ▼                                ▼ (everything else still passes the policy gate)
   │                         inbox (slow path) ──tick──▶ perceive / hypothesize / schedule / sleep
   ◀━━ say() / invoke("channel:<dev>","say") ━━ outbox (kind="outbox" memory)
        online → deliver immediately; offline → queue, redeliver in time order on reconnect; if expired, it decays and is no longer sent
```

- **Reflex arc (`reflex.py`)** — deterministic rules evaluated **within that single ingest call** (millisecond-scale, zero LLM): heart rate ≥ 160, an ASR-heard distress word → `say` + `invoke` on the spot, no waiting for the next beat. A refractory period prevents an ongoing emergency from alerting every minute; each action is an auditable `kind="reflex"` memory. The slow path is unaffected — the signal still lands in inbox and is digested by tick.
- **Urgent bypass (`policy.py`)** — importance ≥ `urgent_at` (default 0.95) bypasses quiet/cooldown/budget, but still logs and still consumes budget: an interruption is still an interruption. A 0.94 "almost urgent" still waits politely until morning.
- **Voice channel (`channel.py`)** — the unified exit for "reply directly." One utterance = one `kind="outbox"` memory; if the device is online it's delivered immediately, if offline it queues and redelivers on reconnect; each connection registers as a capability `channel:<device>`, and any watcher/agent can speak by `bus.invoke`-ing it. If expired it naturally decays and won't suddenly pop up a week later.
- **The assembled product form (`brain/server.py`)** — `uvicorn brain.server:app` gets you all of the above directly: ingress pump + scheduler + policy gate + reflex + channel wired up out of the box. One device, one `WS /channel/{device}`: a frame uplink is an envelope, the brain's words downlink anytime. The LLM layer (triage perception / nightly sleep) hooks on via `BRAIN_EXTENSIONS=integrations.pyagent.extension` with zero changes to server code — the extension module gets a `Runtime` handle (brain/ingress/reflex/gate/channels) and plugs into whichever layer it wants.

```bash
python examples/fullduplex_life.py   # run zero-dependency: reflex acts in real time → polite defer → offline redelivery → nighttime sleep
```

---

## Connect a real LLM agent (`integrations/pyagent`)

The kernel deliberately contains no LLM. `integrations/pyagent/` is an **additive** adapter layer that joins this brain (memory + bus) with a ReAct agent framework ([pyagent](../../pyagent)) into a complete agent system — this brain supplies what the latter lacks (**decay-based long-term memory + a proactive heartbeat**), and the latter supplies what this brain lacks (**reasoning**).

- `brain_tools.py` — exposes `remember/recall/forget/reinforce` as agent tools (adapter A).
- `agent_capability.py` — registers an LLM agent as a bus capability (adapter B): `bus.invoke` drives the real agent, and the heartbeat can proactively call it too.
- `triage.py` — the **perception/triage agent**: user input is natural language; it decides three real things for the brain: **① whether it should enter memory ② how to archive it (kind/salience/tags/audience) ③ whether to dispatch it to a registered agent**. These three decisions are its tool calls.
- `coach.py` — the study-coach sub-agent (replacing the old echo stub in tests): a real LLM, `recall`s history → gives advice → `ingest`s the advice back into the brain.
- `focus.py` — the **focus dimension**: an aspect the user opts in to be watched on (emotion/habit/goal…), which is just a `kind="focus"` memory; triage recalls it to steer archiving. Emotion/interest/habit don't enter the schema — they're just focus dimensions (tags).
- `consolidate.py` — **sleep consolidation + proactive reflection**: `sleep_consolidate` compresses a day's raw records into one digest, forgets the absorbed ones, then runs `decay_sweep` (compress/merge/forget/recompute); `install_reflection` installs a heartbeat watcher — a sustained low mood proactively calls the support agent to care (pass `gate=` to go through the policy gate). Mechanical forgetting belongs to the kernel; intelligent compression/caring belongs here. The "streak" in reflection is now a special case of `cortex.HypothesisEngine.rule(...)`; for a new dimension, use the latter directly.
- `induction.py` — **sleep induction**: each night, **before** digest compression, the LLM induces "candidate need hypotheses" from the day's raw memories and feeds them to `HypothesisEngine.propose` (repetition is the day's most valuable signal, so induce before compressing). Mounted via `register_sleep_capability(..., induce=...)`.
- `bridge.py` — async (brain) / sync (agent) bridge; `llm_config.py` — reuses pyagent's `config.yaml`.

> These are **all additive**: memory (focus/digest), capability plugins (coach/support), heartbeat watchers, bus transports. The kernel (`brain/`, 2 tables) is **untouched**. `brain_tools` gains an optional `clock` injection for simulated time — in line with the `t=` found throughout the kernel, not a new mechanism.

**The user stories are in `examples/`, not `tests/`.** `examples/` are runnable narrative scenarios; `tests/` are narrow, deterministic assertions. The 8 user stories each have an `examples/story_*.py`, plus two advanced scenarios (see [`examples/README.md`](examples/README.md)).

```bash
python examples/story_d1_coach.py     # real-LLM user story: NL → triage → dispatch to a real coach → advice fed back
python examples/sim_life.py           # N-day life simulation: inflow → archive → nightly sleep consolidation → proactive caring at a low ebb (scripted, zero network)
python examples/sim_life.py --real    #   └ same simulation with a real LLM
python examples/external_fschool.py   # external hookup: brain calls a real external service via kind="http" (mock FschoolAI) + feed-back
python tests/test_pyagent_wiring.py   # wiring regression assertions (scripted FakeLLM, no network)
```

This upgrades the README's "wire up an agent (pick one of three)" from an echo stub into proof of a **real LLM agent running bidirectionally on the bus**.

### Orchestration: who schedules / who triggers / how the loop closes

The whole system has **only two triggers**: `ingest` (the sole entry, reactive — the outside world drops raw information as a `kind="inbox"` memory) and `tick` (the sole engine, proactive — runs all watchers on a beat). The host (in production it's the background heartbeat in `brain/server.py`, or cron; in examples it's the harness) **provides only the pulse + entry, no business logic**. Cognition is entirely watchers on tick, in order: **perceive** (triage eats inbox) → **schedule** (the scheduler reads the `kind="schedule"` plan and invokes when due, e.g. nightly sleep) → **reflect** (detect accumulated patterns → proactively invoke an agent). **The loop closes**: ingest writes a memory → tick's watcher reads the memory and invokes an agent → the agent ingests the result back → becomes a new memory → read again on the next beat, with decay guaranteeing no bloat.

This set of **mechanisms** (inbox pump, scheduler) lives in the zero-dependency `cortex/`; `integrations/pyagent/runtime.py` only does LLM wiring and a thin synchronous-host wrapper (`install_triage_watcher` returns an `Ingress`, on which you can keep calling `ing.register("sensor", ...)` to plug perceivers for other hardware) — calendar, like todo, is just memory + watcher, **with zero kernel change**. `examples/closed_loop.py` shows it: the host only ever does `ingest + tick`, the rest the brain self-drives.

```bash
python examples/closed_loop.py        # closed loop: host only ingest+tick; triage/scheduling/reflection are all the brain's watchers
```

---

## Run forms

```bash
python examples/quickstart.py            # in-memory build, zero dependencies, full end-to-end demo
pip install '.[server]'  && uvicorn brain.server:app      # full-duplex service (REST+WS+heartbeat, cortex assembled)
pip install '.[postgres]'&& export DATABASE_URL=postgres://...   # switch to Postgres storage
pip install '.[mcp]'     && python -m brain.mcp_server    # as an MCP server (also used by kind="mcp" to call external MCPs)
```

HTTP surface: `/remember /recall /forget/{id} /reinforce/{id} /capabilities /capabilities/register /invoke /ingest /confirm/{id} /tick /health`
Full-duplex surface: `WS /channel/{device}` — each uplink frame is an ingress envelope (passes the reflex fast path, then lands in inbox),
the brain pushes `{"type":"say",...}` downlink anytime; offline backlog is redelivered on reconnect.

Environment variables: `BRAIN_SUBJECT` `BRAIN_TICK_SECONDS` `BRAIN_QUIET=22-8` `BRAIN_DAILY_BUDGET`
`BRAIN_EXTENSIONS` (LLM layer: `integrations.pyagent.extension`) `BRAIN_SLEEP_HOUR`

---

## File map

```
brain/
  store.py            # the only persistence: Memory + InMemoryStore + PostgresStore (same interface)
  memory.py           # remember / recall / reinforce / forget / decay forgetting
  bus.py              # registry + invoke (brain→agent, local/http/real MCP) + ingest (agent→brain)
  core.py             # Brain: strings the three + the heartbeat together
  server.py           # the assembled full-duplex service: REST + WS /channel + heartbeat + BRAIN_EXTENSIONS
  mcp_server.py       # exposes the brain as a standard MCP server
  schema.sql          # two tables: memory + capability
  capabilities/todo.py# the first capability, and the template for all human capabilities (with a proactive watcher)
cortex/               # zero-dependency derived layer (thick intelligence on top of recall)
  ingress.py          #   multimodal entry: one envelope + per-modality perceivers + event-order pump + deadletter
  reflex.py           #   reflex arc: millisecond fast path at entry (critical signals don't wait for the heartbeat; refractory prevents nagging)
  channel.py          #   voice channel: outbox queue + push-on-online / redeliver-on-reconnect when offline (reply directly)
  hypothesis.py       #   mine needs out of noise: evidence accrual → promotion; wrong guesses decay naturally
  policy.py           #   policy gate: importance/quiet-hours/cooldown/budget + urgent bypass + user confirmation
  scheduler.py        #   schedule table: kind="schedule" invokes when due (nightly sleep relies on it)
  semantic.py         #   zero-dependency semantic index (swap in any embedder; the protocol is only .embed)
integrations/pyagent/ # additive layer: connect the brain to a real LLM agent (triage + bidirectional bus + sub-agents + focus + sleep consolidation/reflection)
  extension.py        #   server extension module: one line of BRAIN_EXTENSIONS hooks on LLM perception + nightly sleep
examples/quickstart.py# one file runs every requirement end-to-end (zero dependencies, no LLM)
examples/fullduplex_life.py # a full-duplex day: reflex acts in real time → polite defer → offline redelivery → nighttime sleep (zero dependencies)
examples/story_*.py   # user stories/scenarios: one each for a1–e1, real-agent architecture (see examples/README.md)
examples/sim_life.py  # N-day life simulation: inflow → archive → sleep consolidation → proactive caring (hybrid: scripted / --real)
examples/external_fschool.py # external hookup: brain calls a real external service via kind="http" + feed-back
tests/                # assertions: 16 integration tests (test_a1…g4, zero dependencies; g4 auto-SKIPs without fastapi)
docs/ strategy/       # historical archive (deprecated old architecture + product vision); see each _ARCHIVE.md
```

---

## Integration tests (assertions; the runnable user-story versions are in `examples/`)

The 16 below are **assertions** — narrow, deterministic, zero-dependency, guarding each invariant. The first 8 each correspond to a **user story**, whose runnable narrative version lives in [`examples/story_*.py`](examples/README.md) (`test_a1` ↔ `story_a1`, and so on); the F/G series correspond to the two advanced scenarios `multimodal_life.py` and `fullduplex_life.py`.

```bash
python tests/run_all.py        # run all 16; any failed assertion errors out
```

| Test | User story | Key verification |
|---|---|---|
| `test_a1_temporal` | Vincent journals for a month | **Temporal accumulation**: old trivia fades naturally, frequently-used facts live on, recall ordering flips with decay |
| `test_b1_isolation` | Alice / Bob, same store | **Multi-user isolation**: private memories invisible to each other, the boundary enforced in `visible()` |
| `test_c1_shared_space` | A family of three sharing a `family` space | **Shared space**: everyone reads/writes, each decays by the space, scopes independent |
| `test_c2_targeted_public` | Targeted share + public notice | **Targeted `audience=[x]` / public `[*]`**: visibility decided by audience not content, no leakage |
| `test_d1_agent_bus` | Wire up the study-coach agent | **Bidirectional bus**: `invoke` (brain→agent) / `ingest` (agent→brain), idempotency, reject unregistered |
| `test_d2_proactive` | A due todo | **Proactive intervention**: on the heartbeat the brain proactively notifies, has a fallback, doesn't nag repeatedly, stops on completion |
| `test_security_multitenant` | Cross-tenant attack surface | **Regression**: idempotency keys isolated by `(subject,idem)`, `forget/reinforce` authorized by ownership |
| `test_e1_longitudinal` | A full month-long narrative | **Integration**: accumulation + sharing + decay + proactive reminders, all consistent along one thread |
| `test_f1_ingress` | Three devices, one envelope | **Multimodal entry**: event-order pump, noise leaves no trace, poison pills go to deadletter without jamming the pipeline |
| `test_f2_semantic` | The same thing said differently | **Semantic index**: paraphrases link up, noise stays separate, decay still applies, embedder is pluggable |
| `test_f3_hypothesis` | Mine needs out of noise | **Hypothesis layer**: rule streak + similarity clustering → evidence accrual → promotion into a focus; rejected ones don't revive |
| `test_f4_policy` | Wanting to speak in the middle of the night | **Policy gate**: importance/quiet-hour defer/cooldown/budget enforced centrally; high-side-effect needs user confirmation |
| `test_g1_reflex` | Night run, heart rate 178 | **Reflex arc**: acts within the ingest call (zero tick), urgent bypasses the gate, refractory prevents nagging, bad rules isolated |
| `test_g2_channel` | Devices come and go | **Voice channel**: offline queue, redeliver in time order on connect, targeted/broadcast, bus replies directly, expired words decay |
| `test_g3_urgent_policy` | A 2 a.m. alert | **Urgent bypass**: urgent skips quiet/cooldown/budget (threshold inclusive of the boundary), still logs, still consumes budget |
| `test_g4_server_runtime` | One WS runs full duplex | **Assembled form**: envelope uplink, urgent replies on the spot, offline backlog redelivered on reconnect, extension wiring (auto-SKIP without fastapi) |

All tests inject simulated time (no reliance on the wall clock), so they're deterministically reproducible. `test_security_multitenant` locks down the two cross-tenant vulnerabilities found in adversarial review and since fixed.

---

## Is it enough: an honest verdict

**Conclusion: as a kernel for "single-person temporal memory," it already has production-grade character; as a "multi-user collaboration / permission" layer, it's currently a workable but needs-hardening sketch.** Three pieces to look at separately:

**✅ Already solid (backed by 16 tests):** store any information, temporal decay forgetting (the strongest point), multi-user read isolation, three read-sharing modes (space/targeted/public), bidirectional bus + pluggable agents (local/http/real MCP), proactive intervention, per-tenant-isolated idempotency, ownership-authorized forget/reinforce; plus the full-duplex quartet — **reflex fast path** (critical signals act within the ingest call), **urgent bypass** (urgent skips quiet/cooldown/budget but leaves a trace and consumes quota), **voice channel** (offline queue / redeliver in order on reconnect / expired decays), **the assembled server** (REST+WS+extension points, full duplex out of the box).

**🟡 Missing but easy to add (without touching the kernel, just add things):**
- **Runtime multi-tenancy**: the storage layer is already multi-tenant, but the HTTP server currently binds a single `BRAIN_SUBJECT`. Just change it to a "per-request / per-user Brain factory" + route WS by subject.
- **Bulk forgetting**: `decay_sweep_all` is added (the heartbeat already uses it), but at scale the decay is computed Python-side and should be pushed down to a SQL decay-score column.
- **Semantic recall**: the schema already reserves pgvector; just wire up embeddings + vector nearest-neighbor. Right now it's lexical matching (the zero-dependency n-gram index in `cortex/semantic.py`, the same slot).
- **A convenience wrapper for writing into a shared space**: currently you must explicitly pass `subject="space"`.
- **Channel authentication**: `WS /channel/{device}` is connectable by anyone; devices should reuse the capability's `mint_key` to verify the key at handshake (additive, doesn't touch the kernel).

**🔴 Needs core changes to do right (honestly, can't do it now):**
- **Revoking a share / narrowing audience**: `update()` only writes back salience/last_seen/forgotten, **not audience** — once shared you can only `forget` (it vanishes for everyone). True revocation needs changing the update contract or a separate authorization table.
- **Fine-grained / field-level consent**: the unit of sharing is "the whole memory"; you can't share just one field inside `body`.
- **Write permission for a shared space / group member management**: `visible()` only governs reads; **writes have no authorization** — know the space name and you can write. A "group" is currently just a string, with no member table, join/leave, or admin.
- **Identity authentication**: `subject`/scope is a caller-asserted string; `mint_key` issues a key but `invoke/ingest` don't verify it. The whole multi-user/sharing model is **undefended against a malicious caller** — this is a security gap, not just a feature gap.
- **Forgetting at scale**: decay is a time-relative application-layer computation that can't be indexed with `WHERE`; at scale it needs a materialized "decay score" column or a redesign of where the computation lives.

**In one sentence:** the three things you raised (temporal accumulation / multi-user / sharing) — the first two are already enough and tested; for the third, "sharing," the **read** side is enough but **write permission, revocation, and authentication** are not, needing a small grants + members + auth layer (additive on the current design, not a rewrite).

---

> The old TypeScript `src/` (a pile of code referencing tables that don't exist, never run) has been removed on this branch. `docs/` and `strategy/` are kept as historical reference, but they describe the **deprecated Supabase multi-table architecture** (not the current 2-table kernel), for history/vision only — see [`docs/_ARCHIVE.md`](docs/_ARCHIVE.md) and [`strategy/_ARCHIVE.md`](strategy/_ARCHIVE.md).
