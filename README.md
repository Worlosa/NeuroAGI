# neuroagi-core

<p align="right"><a href="./README.en.md">English</a> · <b>简体中文</b></p>

> 一个 brain,只有三个原语。

```
remember(...)   存任意信息
recall(...)     读回还“活着”的信息（遗忘是自动的）
bus             插入 agent/skill；调用它们；也被它们喂；并能主动干预
```

---

## 设计哲学（一句话）

> **Brain = 一条 append-only 记忆流（存任意信息）+ 衰减式 recall（自然遗忘）+ 双向能力总线（agent/skill 插件,可主动干预）。**

整个核心 5 个文件、2 张表、核心零依赖。其它一切（todo、提醒、任意 agent）都是往总线上挂一个 capability,不动核心。

---

## 为什么是这三个原语

| 需求 | 怎么满足 | 在哪 |
|---|---|---|
| **存任意信息** | 一张 `memory` 表,`body` 是 JSONB,什么都能塞 | `store.py` / `schema.sql` |
| **可以遗忘** | `salience × 时间衰减`；recall 即强化（use it or lose it）；低于阈值被遗忘（仍留审计） | `memory.py` |
| **打通 todo 及人类能力** | todo 就是 `kind="todo"` 的一条记忆 + 一个 capability；其它能力照抄这个模板 | `capabilities/todo.py` |
| **注册并调度 agent** | `bus.register(...)`,capability 注册表 | `bus.py` |
| **接入任意 agent** | 三种轻量 transport：`local` / `http` / `mcp` | `bus.py` / `mcp_server.py` |
| **双向 + 主动干预** | `invoke`(脑→agent) + `ingest`(agent→脑) + `watch`/`tick`(心跳主动出手) | `bus.py` / `core.py` |
| **极简** | 核心零依赖；内存版 `python examples/quickstart.py` 即可全程跑通 | 全部 |

遗忘是确定性的时间函数,不需要 LLM：

```
effective(m, t) = m.salience × exp(-λ · 距上次出现的天数)     # 半衰期默认 14 天
```

---

## 设计思路:三个赌注

整套设计就是三个有意识的取舍。理解了这三点,就理解了为什么它能「最简但好扩展」。

**赌注 1:一切都是一条记忆,只有一张表。**
不为 todo、笔记、信号、意图各开一张表;它们只是 `kind` 不同、`body`(JSONB)不同的同一种东西。
- 好处:新增任何信息类型 = 换个 `kind`,**零 schema 改动**。「存任意信息」天然成立。
- 代价:强结构化查询要靠 JSONB / tags,而不是专用列。在「个人 brain」这个规模上,这个代价可以忽略。

**赌注 2:遗忘是默认行为,不是额外功能。**
传统数据库默认「永久保留」,要费力去做 TTL/清理。大脑相反:**默认会忘,要费力才记住**。
- `salience × 时间衰减` + 「recall 即强化」(用到就续命)→ 常用的自然变清晰,没用的自己淡出。
- 这把「数据膨胀」从一个要治理的问题,变成了系统的内生属性。被遗忘的记忆软删除(留 `forgotten_at`)以便审计/反悔。

**赌注 3:能力是插件,方向是双向的。**
brain 不内置任何具体功能(连 todo 都是插件)。一个 capability 就是 `{name, transport, manifest}`,三种 transport(`local`/`http`/`mcp`)覆盖从「同进程函数」到「远端任意 agent」。
- **双向**是关键:`invoke`(脑→agent)让脑能调度别人;`ingest`(agent→脑)让别人喂脑;`watch`/`tick` 心跳让脑**在没人提问时自己出手**(主动干预)。
- 这就是为什么它不是一个「被动问答的记忆库」,而是一个能调度生态、主动做事的 brain。

**分层:内核薄,智能厚。**
`remember/recall/bus` 是不变的薄内核。世界模型、知识图谱、因果/预测这些「厚智能」是 recall 之上的**派生层**——永远是记忆流的纯函数,可整体重算,挂了也不污染记忆。**先有这颗内核,智能层慢慢往上长,而内核不变。**

**明确的非目标(为了「最简」放弃的):** 不做通用关系数据库、不做强一致分布式、不在内核里塞 LLM、不做复杂权限矩阵。这些要么是派生层的事,要么是用插件加。

---

## 多用户与共享

同一套内核天然支持多用户和「时序不断积累」,并新增了一个极简的共享原语。

- **每条记忆有一个 `subject`(scope)** —— 可以是一个用户,也可以是一个「共享空间」。
- **多用户隔离**:不同 `subject` 互不可见。`recall` 只返回你能读的 scope。
- **时序积累**:记忆带 `happened_at`/`last_seen_at`;时间推进→旧记忆衰减→`recall` 结果随时间变化、低于阈值被遗忘。
- **三种共享方式**(都只靠 `subject` + `audience` 两个字段):

```python
# 1) 共享空间:多个用户读写同一个 space
alice = Brain(store, subject="alice", reads=["team:acme"])   # 能读自己 + 团队空间
await alice.remember({"note": "Q3 计划"}, subject="team:acme")  # 写进团队空间
bob   = Brain(store, subject="bob",   reads=["team:acme"])     # bob 也能读到

# 2) 定向共享:把某条记忆单独分享给某人
await alice.remember({"note": "给 bob 看"}, audience=["bob"])   # 仅 bob 额外可读

# 3) 公开:audience=["*"] 谁都能读
await alice.remember({"note": "公告"}, audience=["*"])
```

`recall(scopes)` 的可见性规则只有一句:**`记忆.subject ∈ 你的 scopes` 或 `记忆.audience 与你的 scopes 有交集`**。共享空间的记忆按空间衰减;被任一读者 recall 都会续命(共享记忆「有人用就活着」)。

---

## 30 秒上手（零依赖）

```bash
python examples/quickstart.py
```

会依次演示：存任意信息 → 让一条琐碎记忆衰减并被遗忘 → 注册一个 agent → 脑调用它 → agent 回灌信号 → **一个到期的 todo 让脑主动 notify**（主动干预,不是被动响应）。

---

## 架构

```
   agents / skills ──register──▶ ┌─────────┐
                    ◀── invoke ──│   bus   │   脑 → agent（调用 / 主动干预）
                    ── ingest ──▶└────┬────┘   agent → 脑（喂信号）
                                      ▼
                              ┌──────────────┐
                              │  memory log  │  存任意信息（append-only）
                              └──────┬───────┘
                                     │ 衰减 / 遗忘
                                     ▼
                              ┌──────────────┐
   主动干预 ◀── invoke agent ──│ watch / tick │  心跳：先遗忘,再让 watcher 检查记忆并出手
                              └──────────────┘
```

派生模型（世界模型、知识图谱、因果/预测）是 recall 之上的**可选层**,永远是记忆流的纯函数,可整体重算 —— 派生挂了也不会污染记忆。先有这颗极简内核,再往上长。

> **一个典型的派生层:LLM 增量维护的 wiki。** 「把原始资料喂进来 → LLM 读取、提炼、整合进一份持续维护的互链 markdown 知识库（实体页/概念页/综合页),而不是每次查询都从零 RAG」——这正是派生层:**raw sources = 记忆流,wiki = recall 之上的综合,整本 wiki 是记忆流的纯函数、可重算**。其 `ingest`(读源→归档→更新交叉引用)对应下面 `integrations/pyagent` 里的 **triage(感知分诊) agent**;其 `lint`(查矛盾/陈旧/孤页)天然就是一个 `watch`/心跳能力。融的是**这个思想**,不是把 Obsidian/搜索引擎等工具塞进零依赖内核。

---

## 接入一个 agent（三选一）

```python
# 1) 本地 skill（同进程）
await brain.bus.register("notify", kind="local", handler=my_async_handler,
                         manifest={"actions": {"send": {}}})

# 2) 任意 HTTP agent：它只需暴露 POST {endpoint}/invoke  body={action,args}
await brain.bus.register("my-agent", kind="http",
                         endpoint="https://my-agent.example.com",
                         manifest={"actions": {...}}, mint_key=True)

# 3) MCP（双向，真协议）：注册任意标准 MCP server,脑经 MCP 协议调它的 tool
await brain.bus.register("calendar", kind="mcp",
                         endpoint="https://cal.example.com/mcp",
                         manifest={"actions": {"create_event": {}}})
#    invoke("calendar", "create_event", {...}) == 对该 server 的 tools/call
#    反向:brain 自己也是一个标准 MCP server → python -m brain.mcp_server
```

脑调用它：`await brain.bus.invoke("my-agent", "do_thing", {...})`
它喂脑：`POST /ingest` 或 MCP `remember(...)`。

## 主动干预（双向的关键）

```python
@brain.watch
async def remind(b):                       # 每次心跳都会跑
    for m in await b.recall(kind="todo"):
        if due(m) and not m.body["done"]:
            await b.bus.invoke("notify", "send", {"text": m.body["title"]})
```

心跳 `tick()` = 先遗忘,再让所有 watcher 检查记忆、按需 `invoke` agent —— 脑在没人提问时也会自己出手。

> 面向用户的主动介入请过**策略闸**（`cortex.PolicyGate`，见下节）：watcher 决定**该不该说**,
> 闸决定**现在能不能说**（勿扰时段自动延期、每日预算、同事冷却、重要性门槛）。
> 主动介入是这类产品的信任生命线,不能靠每个 watcher 自律。

---

## 多模态输入 + 派生层（`cortex/`，零依赖）

ASR 录音笔只是第一种硬件;视觉、健康传感器等都走**同一条管道**。`cortex/` 是内核之上的
零依赖派生层（README 一直承诺的「recall 之上的厚智能」的落点）——接传感器不需要 LLM 框架:

```
硬件信号 ──ingest_signal──▶ inbox(信封) ──tick──▶ 按模态路由 perceiver ──▶ 提炼成记忆/丢噪声
                                                  │ 失败重试有上限 → deadletter（毒丸不卡管道）
   ┌──────────────────────────────────────────────┘
   ▼
hypothesis 层:重复/相似的信号 → 聚成「需求假设」→ 证据累积、置信度渐进 → 过阈值升格
   ▼                                                （成 focus / 主动向用户确认;猜错的自然衰减掉）
policy 闸:勿扰时段延期(复用 schedule 契约,次日 scheduler 再入闸)、每日预算、冷却、重要性
```

**入口信封**（硬件与脑之间唯一的契约;新设备 = 注册一个 perceiver,其余全不动）:

```python
await ingest_signal(brain, modality="asr",       device="recorder", text="...", speaker="vincent",
                    session="s1", confidence=0.82, t=...)
await ingest_signal(brain, modality="vision",    device="glasses",  text="白板:Q3 OKR")
await ingest_signal(brain, modality="sensor:hr", device="band",     data={"hr": 102})

ing = Ingress(brain);  ing.register("asr", my_asr_perceiver)        # LLM triage 或脚本规则
ing.register("sensor", make_sensor_perceiver(threshold_rule))       # 传感器多数只要阈值规则
ing.install()                                                       # 没注册的模态 → deadletter,不丢
```

**从噪声中挖需求**（`hypothesis.py`,reflection streak 的泛化）:

```python
engine = HypothesisEngine(brain)                  # 聚类:重复即信号,语义连起换说法的同一件事
engine.rule("emotion:negative", "情绪持续低落,需要关怀", dimension="情绪")   # tag 连击=确定性证据
engine.install()                                  # 升格默认铸成 focus;猜错的 resolve(accept=False) 后不复活
```

语义层 `semantic.py` 默认是零依赖字符 n-gram 哈希(确定性,够连「想换工作/换工作的念头」),
要真同义(跳槽↔换工作)就换任何带 `.embed(text)->list[float]` 的对象——协议只有这一个方法。
LLM 版的感知与归纳在 `integrations/pyagent`(`make_triage_perceiver`/`make_sleep_induction`),同一插槽。

```bash
python examples/multimodal_life.py   # 零依赖跑通全链路:三硬件→建模→勿扰延期→次日开口
```

---

## 全双工:实时反射 + 出声通道（`cortex/`，零依赖）

多模态信封解决了「任意信息流入」;全双工补上另外两块:**关键时刻不等心跳**,以及
**脑随时能开口**。心率 178 不能等 30 秒后的下一拍,被延期的关心也得有地方说出口。

```
            上行(信封 ingest)                          下行(outbox say)
设备 ━━ WS /channel/{device} ━━▶ reflex 快路径(毫秒,零 LLM) ─┐ urgent ≥ 0.95
   │                               │同一信号照样落 inbox      │ 绕过勿扰/冷却/预算
   │                               ▼                         ▼ (其余照常过策略闸)
   │                         inbox(慢路径) ──tick──▶ 感知 / 假设 / 调度 / 睡眠
   ◀━━ say() / invoke("channel:<dev>","say") ━━ outbox(kind="outbox" 记忆)
        在线→立即送达;离线→排队,重连按时间序补达;过期的话自然衰减,不再送
```

- **反射弧（`reflex.py`）**——确定性规则在 **ingest 这一次调用内**评估(毫秒级、零 LLM):
  心率 ≥160、ASR 听到呼救词,当场 `say` + `invoke`,不等下一拍。不应期(refractory)
  防止持续危急每分钟告警一次;每次出手都是一条 `kind="reflex"` 记忆,可审计。
  慢路径不受影响——信号照样落 inbox 被 tick 消化。
- **紧急旁路（`policy.py`）**——importance ≥ `urgent_at`(默认 0.95)绕过勿扰/冷却/预算,
  但仍记日志、仍占预算:打扰就是打扰。0.94 的「几乎紧急」照样乖乖等到早上。
- **出声通道（`channel.py`）**——「直接回复」的统一出口。一句话 = 一条 `kind="outbox"`
  记忆;设备在线立即送达,离线排队、重连补发;每个连接注册成 capability
  `channel:<device>`,任何 watcher/agent `bus.invoke` 它即可开口。过期的话自然衰减,
  不会一周后突然蹦出来。
- **组装好的产品形态（`brain/server.py`）**——`uvicorn brain.server:app` 直接得到上述
  全部:ingress 泵 + 调度器 + 策略闸 + 反射 + 通道开箱即接线。一台设备一条
  `WS /channel/{device}`:帧上行即信封,脑的话随时下行。LLM 层(triage 感知/夜间睡眠)
  用 `BRAIN_EXTENSIONS=integrations.pyagent.extension` 挂上,server 代码零改动——
  扩展模块拿到一个 `Runtime` 句柄(brain/ingress/reflex/gate/channels),想插哪层插哪层。

```bash
python examples/fullduplex_life.py   # 零依赖跑通:反射实时出手→礼貌延期→离线补达→夜间睡眠
```

---

## 接真 LLM agent（`integrations/pyagent`）

内核刻意不含 LLM。`integrations/pyagent/` 是一层**加法适配器**,把本脑(记忆+总线)和一个 ReAct agent 框架([pyagent](../../pyagent))拼成一个完整 agent 系统——本脑补全后者缺的**衰减式长期记忆 + 主动心跳**,后者补全本脑缺的**推理**。

- `brain_tools.py` —— 把 `remember/recall/forget/reinforce` 暴露成 agent 的 tool(适配器 A)。
- `agent_capability.py` —— 把一个 LLM agent 注册成总线能力(适配器 B):`bus.invoke` 即驱动真 agent,心跳也能主动调它。
- `triage.py` —— **感知/分诊 agent**:用户输入是自然语言,它替脑判断三件现实的事:**① 要不要进入记忆 ② 如何归档(kind/salience/tags/audience) ③ 要不要调度给某个注册的 agent**。这三个决策就是它的 tool 调用。
- `coach.py` —— study-coach 子 agent(替代旧测试里的 echo 桩):真 LLM,`recall` 读历史→给建议→把建议 `ingest` 回脑。
- `focus.py` —— **关注维度**:用户 opt-in 想被关注的方面(情绪/习惯/目标…),只是一条 `kind="focus"` 记忆;triage recall 它来 steer 归档。情绪/兴趣/习惯不进 schema,只是 focus 的维度(tag)。
- `consolidate.py` —— **睡眠整理 + 主动反思**:`sleep_consolidate` 把一天原始记录压成 1 条 digest、遗忘被吸收的、再 `decay_sweep`(压缩/合并/遗忘/重算);`install_reflection` 装一个心跳 watcher——情绪连续低落就主动调 support agent 关心(传 `gate=` 则过策略闸)。机械遗忘归内核,智能压缩/关心归这里。reflection 的「连击」如今是 `cortex.HypothesisEngine.rule(...)` 的特例,新维度建议直接用后者。
- `induction.py` —— **睡眠归纳**:每夜在 digest 压缩**之前**,LLM 从当天原始记忆里归纳「候选需求假设」喂给 `HypothesisEngine.propose`(重复是当天最有价值的信号,先归纳再压缩)。经 `register_sleep_capability(..., induce=...)` 挂载。
- `bridge.py` —— 异步(脑)/同步(agent)桥;`llm_config.py` —— 复用 pyagent 的 `config.yaml`。

> 这些**全是加法**:记忆(focus/digest)、能力插件(coach/support)、心跳 watcher、总线 transport。内核(`brain/`、2 张表)**零改动**。`brain_tools` 多了个可选 `clock` 注入仿真时间——和内核到处的 `t=` 一脉相承,不是新机制。

**用户故事是 `examples/`,不是 `tests/`。** `examples/` 是可运行的叙事场景;`tests/` 是窄而确定的断言。8 个用户故事各有一个 `examples/story_*.py`,外加两个进阶场景(见 [`examples/README.md`](examples/README.md))。

```bash
python examples/story_d1_coach.py     # 真 LLM 用户故事:NL → 分诊 → 调度给真·教练 → 建议回灌
python examples/sim_life.py           # N 天生活仿真:流入→归档→每夜睡眠整理→低潮主动关心(脚本化,零网络)
python examples/sim_life.py --real    #   └ 同一仿真换真 LLM
python examples/external_fschool.py   # 外部接入:脑经 kind="http" 调真·外部服务(mock FschoolAI)+回灌
python tests/test_pyagent_wiring.py   # 接线回归断言(脚本化 FakeLLM,无需网络)
```

这把 README 里「接入一个 agent(三选一)」从 echo 桩升级成了**真 LLM agent 在总线上双向跑通**的实证。

### 编排：谁调度 / 谁触发 / 如何闭环

整个系统**只有两个触发器**：`ingest`(唯一入口,反应式——外部世界把原始信息落成一条 `kind="inbox"` 记忆)和 `tick`(唯一引擎,主动式——按节拍跑所有 watcher)。host(生产是 `brain/server.py` 的后台心跳,或 cron;示例里是 harness)**只提供脉搏 + 入口,不含业务逻辑**。认知全是 tick 上的 watcher,按序:**感知**(triage 吃 inbox)→**调度**(scheduler 读 `kind="schedule"` 计划表,到点 invoke,如每夜 sleep)→**反思**(检测累积模式→主动 invoke agent)。**闭环**:ingest 写记忆 → tick 的 watcher 读记忆、invoke agent → agent 把结果 ingest 回来 → 成新记忆 → 下一拍再被读,衰减保证不膨胀。

这套的**机制**(inbox 泵、调度器)在零依赖的 `cortex/` 里;`integrations/pyagent/runtime.py` 只做 LLM 接线和同步宿主的薄包装(`install_triage_watcher` 返回 `Ingress`,可继续 `ing.register("sensor", ...)` 给其它硬件插感知器)——calendar 和 todo 一样只是记忆 + watcher,**内核零改动**。`examples/closed_loop.py` 跑给你看:host 全程只有 `ingest + tick`,其余 brain 自驱。

```bash
python examples/closed_loop.py        # 闭环:host 只 ingest+tick,triage/调度/反思都是 brain 的 watcher
```

---

## 运行形态

```bash
python examples/quickstart.py            # 内存版,零依赖,全程演示
pip install '.[server]'  && uvicorn brain.server:app      # 全双工服务（REST+WS+心跳,cortex 已组装）
pip install '.[postgres]'&& export DATABASE_URL=postgres://...   # 换 Postgres 存储
pip install '.[mcp]'     && python -m brain.mcp_server    # 作为 MCP server（kind="mcp" 调外部 MCP 也用它）
```

HTTP 面：`/remember /recall /forget/{id} /reinforce/{id} /capabilities /capabilities/register /invoke /ingest /confirm/{id} /tick /health`
全双工面：`WS /channel/{device}` —— 上行每帧是一个入口信封（过反射快路径再落 inbox）,
下行脑随时推 `{"type":"say",...}`;离线积压重连补达。

环境变量：`BRAIN_SUBJECT` `BRAIN_TICK_SECONDS` `BRAIN_QUIET=22-8` `BRAIN_DAILY_BUDGET`
`BRAIN_EXTENSIONS`（LLM 层:`integrations.pyagent.extension`）`BRAIN_SLEEP_HOUR`

---

## 文件地图

```
brain/
  store.py            # 唯一的持久化：Memory + InMemoryStore + PostgresStore（同一接口）
  memory.py           # remember / recall / reinforce / forget / 衰减遗忘
  bus.py              # 注册表 + invoke(脑→agent,local/http/真MCP) + ingest(agent→脑)
  core.py             # Brain：把三者 + 心跳串起来
  server.py           # 组装好的全双工服务：REST + WS /channel + 心跳 + BRAIN_EXTENSIONS
  mcp_server.py       # 把 brain 暴露成标准 MCP server
  schema.sql          # 两张表：memory + capability
  capabilities/todo.py# 第一个能力,也是所有人类能力的模板（含主动 watcher）
cortex/               # 零依赖派生层（recall 之上的厚智能）
  ingress.py          #   多模态入口：一个信封 + 按模态感知器 + 事件序泵 + 死信
  reflex.py           #   反射弧：入口毫秒级快路径（关键信号不等心跳;不应期防唠叨）
  channel.py          #   出声通道：outbox 排队 + 在线即推 / 离线重连补达（直接回复）
  hypothesis.py       #   从噪声挖需求：证据累积→升格;猜错自然衰减
  policy.py           #   策略闸：重要度/勿扰/冷却/预算 + urgent 紧急旁路 + 用户确认
  scheduler.py        #   计划表：kind="schedule" 到点 invoke（睡眠每夜跑就靠它）
  semantic.py         #   零依赖语义索引（可换任何 embedder,协议只有 .embed）
integrations/pyagent/ # 加法层：脑接真 LLM agent（分诊 + 双向总线 + 子 agent + focus + 睡眠整理/反思）
  extension.py        #   server 扩展模块：BRAIN_EXTENSIONS 一行挂上 LLM 感知 + 每夜睡眠
examples/quickstart.py# 一个文件跑通全部需求（零依赖，无需 LLM）
examples/fullduplex_life.py # 全双工的一天：反射实时出手→礼貌延期→离线补达→夜间睡眠（零依赖）
examples/story_*.py   # 用户故事/场景：a1–e1 各一个，真 agent 架构（见 examples/README.md）
examples/sim_life.py  # N 天生活仿真：流入→归档→睡眠整理→主动关心（混合：脚本化/--real）
examples/external_fschool.py # 外部接入：脑经 kind="http" 调真·外部服务 + 回灌
tests/                # 断言：16 个集成测试（test_a1…g4,零依赖;g4 无 fastapi 自动 SKIP）
docs/ strategy/       # 历史归档（已废弃的旧架构 + 产品愿景）；见各自的 _ARCHIVE.md
```

---

## 集成测试（断言；用户故事的可运行版在 `examples/`）

下面 16 个是**断言**——窄而确定、零依赖,守住每条不变量。前 8 个各自对应一个**用户故事**,
故事的可运行叙事版在 [`examples/story_*.py`](examples/README.md)(`test_a1` ↔ `story_a1`,以此类推);
F/G 系列对应 `multimodal_life.py` 与 `fullduplex_life.py` 两个进阶场景。

```bash
python tests/run_all.py        # 跑全部 16 个；任一断言失败即报错
```

| 测试 | 用户故事 | 重点验证 |
|---|---|---|
| `test_a1_temporal` | Vincent 记一个月日记 | **时序积累**:旧琐事自然淡出,常用事实续命,recall 排序随衰减翻转 |
| `test_b1_isolation` | Alice / Bob 同库 | **多用户隔离**:私有记忆互不可见,边界在 `visible()` 强制 |
| `test_c1_shared_space` | 一家三口共享 `family` 空间 | **共享空间**:人人读写、按空间各自衰减、scope 独立 |
| `test_c2_targeted_public` | 定向分享 + 公开通知 | **定向 `audience=[x]` / 公开 `[*]`**:可见性由 audience 而非内容决定,不泄漏 |
| `test_d1_agent_bus` | 接入 study-coach agent | **双向总线**:`invoke`(脑→agent)/`ingest`(agent→脑)、幂等、拒绝未注册 |
| `test_d2_proactive` | 到期 todo | **主动干预**:心跳上脑主动 notify,有 fallback,不重复唠叨,完成即停 |
| `test_security_multitenant` | 跨租户攻击面 | **回归**:幂等键按 `(subject,idem)` 隔离、`forget/reinforce` 按归属鉴权 |
| `test_e1_longitudinal` | 一个月完整叙事 | **综合**:积累 + 共享 + 衰减 + 主动提醒,一条线全部一致 |
| `test_f1_ingress` | 三种硬件一个信封 | **多模态入口**:事件序泵、噪声不留痕、毒丸进死信不卡管道 |
| `test_f2_semantic` | 换说法的同一件事 | **语义索引**:paraphrase 连起、噪声分开、衰减仍生效、embedder 可插拔 |
| `test_f3_hypothesis` | 从噪声挖需求 | **假设层**:规则连击 + 相似聚类→证据累积→升格成 focus;驳回不复活 |
| `test_f4_policy` | 半夜想开口 | **策略闸**:重要度/勿扰延期/冷却/预算集中执行;高副作用须用户确认 |
| `test_g1_reflex` | 夜跑心率 178 | **反射弧**:在 ingest 调用内出手(零 tick)、urgent 绕闸、不应期防唠叨、坏规则隔离 |
| `test_g2_channel` | 设备来来去去 | **出声通道**:离线排队、上线按时间序补达、定向/广播、bus 直接回复、过期话衰减 |
| `test_g3_urgent_policy` | 凌晨两点的告警 | **紧急旁路**:urgent 绕过勿扰/冷却/预算(阈值含边界),仍记日志、仍占预算 |
| `test_g4_server_runtime` | 一条 WS 跑全双工 | **组装形态**:信封上行、紧急当场回话、离线积压重连补达、扩展接线(无 fastapi 自动 SKIP) |

所有测试都注入模拟时间(不依赖墙钟),因此确定可复现。`test_security_multitenant` 锁定了对抗性评审发现并已修复的两个跨租户漏洞。

---

## 够不够:诚实裁决

**结论:作为「单人时序记忆」的内核,已经是生产级气质;作为「多用户协作/权限」层,目前是一个能跑通但需要补强的草图。** 三块要分开看:

**✅ 已经扎实(16 个测试背书):** 存任意信息、时序衰减遗忘(最强项)、多用户读隔离、三种读共享(空间/定向/公开)、双向总线 + 可插拔 agent(local/http/真 MCP)、主动干预、按租户隔离的幂等、归属鉴权的 forget/reinforce;以及全双工四件套——**反射快路径**(关键信号在 ingest 调用内出手)、**紧急旁路**(urgent 绕过勿扰/冷却/预算但留痕占额)、**出声通道**(离线排队/重连按序补达/过期衰减)、**组装好的 server**(REST+WS+扩展点,开箱即全双工)。

**🟡 缺但好补(不动内核,加东西即可):**
- **运行时多租户**:存储层已多租户,但 HTTP server 目前绑单个 `BRAIN_SUBJECT`。改成「按请求/按用户的 Brain 工厂」+ 按 subject 路由 WS 即可。
- **全量遗忘**:已加 `decay_sweep_all`(心跳已用),但大规模下衰减在 Python 端算,应下沉到 SQL 的衰减分数列。
- **语义 recall**:schema 已留 pgvector,接 embedding + 向量近邻即可,现在是词面匹配(零依赖 n-gram 索引在 `cortex/semantic.py`,同一插槽)。
- **写进共享空间的便捷封装**:目前要显式 `subject="space"`。
- **通道鉴权**:`WS /channel/{device}` 任何人可连;设备应复用 capability 的 `mint_key` 在握手时验 key(加法,不动内核)。

**🔴 要动核心才能做对(诚实说,现在做不到):**
- **撤销分享 / 收窄 audience**:`update()` 只回写 salience/last_seen/forgotten,**不回写 audience**——分享出去只能 `forget`(对所有人消失)。真正的撤销需要改 update 契约或独立的授权表。
- **细粒度 / 字段级 consent**:共享单位是「整条记忆」,无法只分享 body 里的某个字段。
- **共享空间的写权限 / 群成员管理**:`visible()` 只管读;**写没有任何鉴权**——知道空间名就能写入。「群」目前只是个字符串,没有成员表、加入/退出、管理员。
- **身份认证**:`subject`/scope 是调用方自报字符串,`mint_key` 发了 key 但 `invoke/ingest` 没校验。整套多用户/共享模型**对恶意调用方未设防**——这是安全缺口,不只是功能缺口。
- **遗忘的规模化**:衰减是时间相对的应用层计算,无法用 `WHERE` 索引,大规模需要物化「衰减分数」列或重新设计计算位置。

**一句话:** 你提的三件事(时序积累 / 多用户 / 共享)——前两件已经够了且有测试;第三件「共享」的**读**已经够、**写权限与撤销/认证**还不够,需要一个 grants + 成员 + 认证 的小层(在当前设计上是加法,不是重写)。

---

> 旧的 TypeScript `src/`（一堆引用了不存在的表、从未运行的代码）已在本分支移除。`docs/`、`strategy/` 作为历史参考保留,但它们描述的是**已废弃的 Supabase 多表架构**(非当前 2 表内核),仅供历史/愿景参考 —— 详见 [`docs/_ARCHIVE.md`](docs/_ARCHIVE.md) 与 [`strategy/_ARCHIVE.md`](strategy/_ARCHIVE.md)。
