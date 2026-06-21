# GAP_ANALYSIS — 从"能跑的内核"到"多人生产级通用大脑"

> 目标愿景：一个**通用 AI 大脑**——任意信息进来即归档、**管理很多人**的信息、通过 **A2A** 让大量 agent 接入生态；agent 能自然聆听/说话、理解视觉、保持持久记忆、随时间深度个性化、感知世界并采取行动。
>
> 本清单基于对 `neuroagi-core-v2` 真实代码的核对（非文档转述），按 **P0/P1/P2** 列出缺口、涉及文件/接口、验收标准。
> 最后更新：2026-06-19。状态图例：✅ 已扎实 · 🟢 已闭环（本轮新增，带测试）· 🟡 有骨架/部分 · 🔴 要动核心。
>
> **2026-06-19 进度**：M1→M4 全量闭缺口完成。P0-1..P0-4 / P1-1..P1-4 / P2-1..P2-3 均已落地并各带集成测试，`tests/run_all.py` 现 **27** 个全绿（每个新增测试在对应小节末标注 🟢）。内核仍零依赖、InMemory/Postgres 双实现对等；所有新能力均为可插拔 seam + 可用默认（embedder/OIDC/ASR/vision 模型缺省关闭，不阻塞零依赖路径）。

---

## 0. 愿景 → 现状能力映射

| 诉求 | 状态 | 依据（文件） |
|---|---|---|
| 任意信息进来可归档 | ✅ | `brain/store.py`(一张 memory 表, JSONB body, 任意 kind) · `integrations/pyagent/triage.py` |
| 持久记忆 + 自然遗忘 | ✅ | `brain/memory.py`(衰减) · `brain/store.py`(PostgresStore) |
| A2A 接入很多 agent | ✅ | `brain/bus.py`(local/http/mcp/a2a) · `integrations/a2a/` |
| 感知 + 互动 + 行动 | ✅ | `cortex/ingress.py` · `bus.invoke` · `core.py`(watch/tick) · `cortex/reflex.py` |
| 随时间深度个性化 | ✅ | `cortex/hypothesis.py` · `integrations/pyagent/focus.py` · `cortex/graph.py`(记忆流重算的知识图谱派生层, P2-2) |
| 自然聆听/说话 | ✅ | `cortex/ingress.py`(`agent_perceiver`, P2-1)/`channel.py`/`reflex.py` · `brain/server.py`(WS)；**ASR/TTS 作为外部 A2A agent 经 bus.invoke 接入（设计如此，模型不进内核）** |
| 理解视觉 | ✅ | `cortex/ingress.py` `modality="vision"` + `agent_perceiver`(P2-1)；**视觉模型作为外部 A2A agent 接入** |
| **管理很多人** | ✅ | 认证身份绑定(P0-1) + 多租户运行时(P0-2) + 共享写权限(P0-3) + 撤销/字段级分享(P0-4/P2-3)，均带测试 |

---

## 1. P0 — 多人生产的硬阻塞（"管理很多人"之前必须做）

### P0-1 身份认证（subject 当前是自报字符串）🟢 已闭环
> **已落地**：server 边界鉴权出身份并绑定为 `subject`，调用方不能再自报；ingest 强制 `subject=认证身份`（`bus.ingest` key 校验仍在）。测试：`tests/test_authz_identity.py`。
- **现状**：`brain/core.py` 的 `subject`/`reads` 是调用方自报；`brain/server.py:242` 的 ingest 取 `subject=payload.get("subject")` **不校验**。唯一已有的校验：`brain/bus.py:160-163` 对**有 minted key 的 capability 来源**的 ingest 做了 key 校验（✅ 这部分已防护）。但用户层的 `remember/recall/forget`、WS 连接、`invoke` 都没有"你是谁"的认证。
- **要做**：在 server 边界引入鉴权（OIDC/JWT 或 per-user token）；把"认证出的身份"绑定为 `subject`，调用方不能再自报；`forget/reinforce` 已按归属鉴权（`core.py:_can_manage`），补上"写 subject 必须等于认证身份"。
- **文件/接口**：`brain/server.py`(请求中间件解析身份→注入 subject)、`brain/core.py`(remember 默认 subject 来自认证而非参数)、`brain/bus.py`(invoke 也带调用方身份)。
- **验收**：伪造他人 `subject` 的请求被拒；新增 `tests/test_authz_identity.py`。

### P0-2 多租户运行时（server 绑单一 subject）🟢 已闭环
> **已落地**：按认证身份的 per-request Brain 工厂（同一 store，按 subject new 视图），WS 按 subject 路由，心跳遍历活跃 subject（`decay_sweep_all`）。测试：`tests/test_multitenant_runtime.py`。
- **现状**：`brain/server.py:72,99` `SUBJECT=os.environ["BRAIN_SUBJECT"]` + `Brain(store, subject=SUBJECT)` —— 整个 HTTP/WS 服务**绑死一个用户**。存储层本身是多租户的（`store.visible(scopes)`），瓶颈在 server。
- **要做**：改成**按请求/按用户的 Brain 工厂**（同一 store，按认证身份 new 一个 Brain 视图）；WS `/channel/{device}` 按 subject 路由；心跳 `tick` 改为**遍历活跃 subject**（`memory.py:decay_sweep_all` 已具备多 subject 扫描）。
- **文件/接口**：`brain/server.py`(Brain 工厂 + 按 subject 路由 + 多租户心跳)、`brain/core.py`(Brain 轻量化可按请求创建)。
- **验收**：一个进程并发服务 N 个用户、互不串数据；`tests/test_multitenant_runtime.py`。

### P0-3 共享空间的写权限与成员管理 🟢 已闭环
> **已落地**：`space_member` 表（reader/writer/admin），写非自身 scope 前校验成员资格（`core._can_write`），admin 管理成员。测试：`tests/test_shared_write_authz.py`。
- **现状**：`store.visible()` 只管**读**可见性；**写没有任何鉴权**——知道空间名（如 `room:psyc201` / `library:psyc201`）就能写入。"群"目前只是个字符串，没有成员表/加入退出/管理员。
- **要做**：新增 `space`/`membership`（或 `grants`）概念——谁能读、谁能写、谁是管理员；写共享 scope 前校验成员资格。
- **文件/接口**：`brain/schema.sql`(新增 `space_member` 表)、`brain/store.py`(成员查询)、`brain/memory.py`/`core.py`(remember 到非自身 subject 时校验写权限)。
- **验收**：非成员写共享空间被拒；成员可读写；`tests/test_shared_write_authz.py`。

### P0-4 撤销分享 / 收窄 audience 🟢 已闭环
> **已落地**：独立 `memory_grant` 表（按 (memory_id, grantee) 授予/撤销，可带 `fields`），`store.visible/grants_for` 据此放行；可单独收回某读者而不影响其他人。仅 owner/空间 admin 可分享或撤销。测试：`tests/test_share_revocation.py`。
- **现状**：`brain/store.py` 的 `update()` 只回写 `salience/last_seen/forgotten/body/tags`，**不回写 `audience`**（PostgresStore 注释明确写了"audience NOT written back on purpose"）。分享出去只能 `forget`（对所有人消失），无法单独收回某个读者。
- **要做**：要么扩展 `update` 契约支持 audience 变更（带审计），要么引入独立的 `grant` 授权表（按 (memory_id, grantee) 授予/撤销），把可见性从"记忆内嵌 audience"迁到"授权表"。
- **文件/接口**：`brain/store.py`(update 契约 或 grant 表)、`brain/memory.py`(visible 逻辑改查授权表)、`brain/schema.sql`。
- **验收**：撤销对某人的分享后，该人 recall 不到，其他读者不受影响；`tests/test_share_revocation.py`。

---

## 2. P1 — 规模化与生态（多人海量数据 / 开放生态）

### P1-1 recall 规模化（语义 + SQL 侧打分）🟢 已闭环
> **已落地**：memory 表加 `embedding vector(256)` 列 + ivfflat 索引（guarded，无 pgvector 仍可建表）；recall 在有 embedder 时走 `store.search` 向量近邻取有界候选，再按 `sim×衰减` 排序（衰减仍主导，褪色记忆不复活）；embedder 为单方法插槽，默认关闭走原词面路径。测试：`tests/test_recall_scale.py`。
- **现状**：`brain/memory.py:71` 先 `store.visible(scopes, limit=2000)` 拉候选，再在 Python 里算衰减分 + `q not in hay` 词面匹配（`memory.py:81`）。`schema.sql` 已 `create extension vector`，但 **memory 表没有向量列**，语义 recall 未接（`cortex/semantic.py` 是零依赖 n-gram，留了 `.embed()` 插槽）。
- **要做**：memory 表加 `embedding vector(N)` 列 + ivfflat/hnsw 索引；recall 走向量近邻 + 衰减分排序，避免 2000 行全量回 Python。`cortex/semantic.py` 的 embedder 换成真模型（同插槽）。
- **文件/接口**：`brain/schema.sql`(向量列+索引)、`brain/store.py`(visible 支持向量检索)、`brain/memory.py`(recall 排序)、`cortex/semantic.py`(embedder)。
- **验收**：百万级记忆下 recall p95 在阈值内；语义召回"换工作↔跳槽"；`tests/test_recall_scale.py`。

### P1-2 遗忘规模化（衰减分下沉 SQL）🟢 已闭环
> **已落地**：物化"越界时间" `forget_due_at`（衰减的解析反函数，STORED 生成列 + 部分索引），`forget_expired` 走单条集合式 `update ... where forget_due_at < now`，不再逐行回 Python；InMemory 用同一 `forget_due_at` 数学保持对等。测试：`tests/test_forgetting_scale.py`。
- **现状**：衰减是"时间相对"的应用层计算（`memory.py:effective_salience`），无法 `WHERE` 索引；`decay_sweep` 逐行回 Python。
- **要做**：物化一个"衰减分数/下次复算时间"列，由 SQL 维护（或定时批处理），让"低于阈值"可用索引筛；大规模遗忘走 SQL。
- **文件/接口**：`brain/schema.sql`(decay_score 列 + 触发器/物化)、`brain/memory.py:decay_sweep(_all)`、`brain/store.py`。
- **验收**：海量记忆的 decay sweep 不随总量线性退化；`tests/test_forgetting_scale.py`。

### P1-3 A2A 生态规模化（注册中心 + OAuth2 + 限流/观测）🟢 已闭环
> **已落地**：① `integrations/a2a/registry.AgentRegistry`（编目 Agent Card，按 capability/tag/skill/text 发现，`wire` 一键挂总线）；② `OAuth2ClientCredentials` 客户端凭据流（短期 token 缓存到过期前，过期/轮换密钥重取；非 OAuth 能力回落静态 bearer）；③ `bus.invoke` 每能力 `TokenBucket` 限流 + 审计 trace span（限流即拒并审计，tracer 异常永不打断调用）。测试：`tests/test_a2a_oauth_registry.py`。
- **现状**：A2A 已可用（`brain/bus.py` kind="a2a" + `integrations/a2a/`，Agent Card 发现，per-partner **bearer** 已加）。但接入是"按配置 `register`"，无目录；鉴权是静态 bearer。
- **要做**：① 发现注册中心/catalog（多 Agent Card 编目，按能力/tag 检索）；② bearer → **OAuth2 客户端凭据流**（每个伙伴公司一套可轮换凭据）；③ 每能力限流 + 调用审计/追踪（Langfuse 之类）。
- **文件/接口**：`integrations/a2a/`(registry.py, oauth)、`brain/bus.py`(invoke 带 OAuth token + 限流钩子 + trace)。
- **验收**：新增伙伴 agent 走 OAuth 接入、被限流与审计；`tests/test_a2a_oauth_registry.py`。

### P1-4 通道鉴权（WS 任何人可连）🟢 已闭环
> **已落地**：设备复用 capability `mint_key`，WS `/channel/{device}` 握手验 key 再放行（keyless 设备保持开放）；与 P0-1 身份打通，统一鉴权基元（`brain/auth.py` mint/verify）。测试：`tests/test_channel_auth.py`。
- **现状**：`brain/server.py` 的 `WS /channel/{device}` 无握手校验（README 已标）。
- **要做**：设备复用 capability 的 `mint_key`（`bus.py` 已能发 key），握手时验 key 再放行；与 P0-1 身份打通。
- **文件/接口**：`brain/server.py`(WS 握手校验)、`cortex/channel.py`。
- **验收**：未授权设备连不上 `/channel`；`tests/test_channel_auth.py`。

---

## 3. P2 — 模态与"厚智能"（设计上是外部件/派生层，不阻塞多人上线）

### P2-1 模态模型作为外部 agent / perceiver 🟢 已闭环
- **要做**：ASR/TTS/视觉模型不进内核——ASR→文本经 `cortex/ingress.ingest_signal(modality="asr")`；视觉模型产出描述/embedding 经 `modality="vision"`；TTS 订阅 `cortex/channel` 的 outbox。每个是一个 A2A agent 或注册一个 perceiver。
- **文件/接口**：`cortex/ingress.py`(注册 perceiver)、外部 A2A agent。
- **验收**：接一个真 ASR + 一个真 vision agent 跑通 `examples/multimodal_life.py` 的真实版。
> **已落地**：新增 `cortex.agent_perceiver(capability, action="perceive")`——把每条 inbox envelope 交给总线上注册的模态模型（`bus.invoke`），把回传文本归档为蒸馏记忆；模型永不入内核，本地 fake 与跨公司 A2A 伙伴接法完全一致（一行 `register` 切换 transport）。模型崩溃走 pump 的重试→deadletter，空回落为噪声丢弃。TTS 出站沿用既有 channel→bus 能力路径。测试：`tests/test_modal_perceivers.py`。

### P2-2 "厚智能"派生层（知识图谱 / 因果 / 预测）🟢 已闭环
- **要做**：作为 recall 之上的**纯函数派生层/心跳 watcher** 增量维护（README 的"LLM 增量维护的 wiki"思路）；可整体重算，挂了不污染记忆。可借鉴 `neuroagi-core`(v1) 的 `brain-compounding/causal-inference/prediction-engine` 领域逻辑，干净重写到 v2 之上。
- **文件/接口**：`cortex/`(新增 worldmodel.py / graph.py 等)、watcher 注册。
- **验收**：知识图谱可由记忆流重算一致；`tests/test_derived_layers.py`。
> **已落地**：新增 `cortex/graph.py`（`WorldModel`+`Graph`）——知识图谱是对记忆流的**纯折叠**：记忆携带的 `relations` 三元组折成有向带权图，边权=活证据记忆数（衰减/遗忘经 recall 自动反映到图上）。心跳 `step()` 只折叠增量（新增进、遗忘退），但**恒等于** `rebuild()` 的从头重算（add/decay/forget 各阶段均断言相等）。该层**只读**、投影驻内存、不回写内核；单条记忆的抽取器崩溃被隔离计数，绝不污染记忆流。关系抽取器为插槽（默认读 `body['relations']`，真 LLM 抽取器同插槽接入）。测试：`tests/test_derived_layers.py`。

### P2-3 字段级 / 细粒度 consent 🟢 已闭环
- **现状**：分享单位是"整条记忆"，无法只分享 body 里的某个字段。
- **要做**：与 P0-4 的 grant 表一起设计字段级授权（投影后再共享）。
- **文件/接口**：`brain/memory.py`(recall 投影)、grant 表 schema。
> **已落地**：`memory_grant.fields` 经 recall **投影**落地——只经字段级 grant 可见的读者（非 owner、不在 audience/public）拿到的是 body 收窄到授权键的**副本**，被扣字段永不离开 store；`fields=None` 分享整条、`fields=[]` 仅分享存在性；owner/audience 始终见全量。新增 `store.touch(mid,t)`：recall 复习只更新 `last_seen_at`，投影视图绝不被回写覆盖真记忆。撤销仍整条切断（P0-4 不变）。测试：`tests/test_field_consent.py`。

---

## 4. 建议里程碑（施工顺序）—— 全部完成 ✅

- **M1 单租户加固** ✅：P1-4 通道鉴权 + a2a bearer/ingest-key 收敛为统一鉴权基元（`brain/auth.py`）。
- **M2 多租户 + 认证（P0，最关键）** ✅：P0-1 身份 → P0-2 多租户运行时 → P0-3 共享写权限 → P0-4 撤销分享。**"管理很多人"这道墙已拿下。**
- **M3 规模化（P1）** ✅：P1-1 语义+SQL recall → P1-2 遗忘下沉 → P1-3 A2A OAuth/注册中心/限流观测。
- **M4 生态与厚智能（P2）** ✅：P2-1 模态外部 agent perceiver、P2-2 知识图谱派生层、P2-3 字段级 consent。

> 一句话：**M1→M4 已全量闭环并各带测试，`tests/run_all.py` 27 个全绿。** 内核仍零依赖、未被触碰；所有新能力都是"可插拔 seam + 可用默认"的加法，单租户/零依赖路径行为不变。下一步是把缺省关闭的 seam 接上真实组件（OIDC/JWT 鉴权后端、真嵌入模型、真 ASR/vision A2A agent、Langfuse tracer），并做 Postgres 压测验证 P1-1/P1-2 的规模目标。

---

## 5. 测试清单（各 gap 已落地）

全部已写并入 `tests/run_all.py`（现 **27** 个集成测试全绿）。原 16 个守住内核不变量；以下 11 个守住多租户/规模/生态边界：

- **M1**：`test_channel_auth`（P1-4 设备握手 + 统一鉴权基元）
- **M2**：`test_authz_identity`(P0-1) · `test_multitenant_runtime`(P0-2) · `test_shared_write_authz`(P0-3) · `test_share_revocation`(P0-4)
- **M3**：`test_recall_scale`(P1-1) · `test_forgetting_scale`(P1-2) · `test_a2a_oauth_registry`(P1-3)
- **M4**：`test_modal_perceivers`(P2-1) · `test_derived_layers`(P2-2) · `test_field_consent`(P2-3)

跑全部：`PYTHONPATH=.:tests python3 tests/run_all.py`（`test_g4_server_runtime` 在未装 fastapi 时 SKIP）。
