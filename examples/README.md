# examples/ — 用户故事 / 用户场景

这里是**用户故事**：可运行、有叙事的真实场景，让你看到「脑 + 真 LLM agent」怎么用。
和 `tests/` 的区别很清楚：

- **`examples/`（这里）= 用户故事 / 场景**。叙事式、给人看的，跑起来打印「发生了什么」，
  用真 agent 架构（自然语言 → 分诊 → 记忆/调度 → 子 agent → 回灌 / 主动）。
- **`tests/` = 针对性断言**。窄、确定、给 CI 看的，验证某条不变量成立（注入时间、零依赖
  或脚本化 FakeLLM）。

每个故事对应 `tests/` 里同名编号的断言测试（`story_a1_*` ↔ `test_a1_*`），一个讲故事、
一个守住它。

## 跑法

```bash
python examples/quickstart.py          # 零依赖：只看内核三原语（无需 LLM / 网络）

# 下面的用户故事用真 LLM（复用 pyagent 的 config.yaml，需要 pyagent 可导入 + 网络）
python examples/story_a1_temporal.py     # A1 时序积累与自然遗忘
python examples/story_b1_isolation.py    # B1 多用户隔离
python examples/story_c1_shared_space.py # C1 共享空间（family）
python examples/story_c2_sharing.py      # C2 定向分享 + 公开通知
python examples/story_d1_coach.py        # D1 调度给真·学习教练子 agent，建议回灌
python examples/story_d2_proactive.py    # D2 主动干预：心跳上脑主动调真·提醒 agent
python examples/story_e1_longitudinal.py # E1 综合：积累+共享+衰减+主动，一条线

# 进阶场景
python examples/fullduplex_life.py       # 全双工的一天：杂乱信号流入 → 反射实时出手（绕过勿扰）→ 离线排队重连补达 → 夜间睡眠整理（零依赖）
python examples/multimodal_life.py       # 多模态硬件：asr/视觉/传感器一个信封 → 需求假设渐进建模 → 策略化主动介入（零依赖）
python examples/classroom_video.py       # 真·课堂视频端到端：classroom_eye 设备信号 → 按学生时序评估 → 关注假设 → 报告（零依赖）
python examples/classroom_semester.py    # 全量回放 ×60 节课：跨课证据累积 → 课后压缩 → 活跃记忆 L52 起恒定（遗忘封顶膨胀）（零依赖,~50s）
python examples/external_fschool.py      # 外部接入：脑经 kind="http" 调真·外部服务(mock FschoolAI)+回灌（无需 LLM）
python examples/sim_life.py              # N 天真实生活仿真（脚本化 LLM，确定性、零网络）
python examples/sim_life.py --real       #   └ 改用真 LLM 看真实归档/摘要/关心
python examples/sim_life.py --days 4     #   └ 只跑前 4 天
python examples/closed_loop.py           # 闭环架构：host 只 ingest+tick，triage/调度/反思都是 brain 的 watcher
```

> `PYAGENT_ROOT` 环境变量可指定 pyagent 仓库位置（默认 `/Users/bytedance/workspace/pyagent`）。
> 没有网络 / 不想接真模型时，看 `tests/test_pyagent_wiring.py`，或直接跑 `sim_life.py`（默认脚本化、零网络）。

## 故事一览

| 故事 | 文件 | 它展示什么（agent 架构视角） |
|---|---|---|
| **A1 时序** | `story_a1_temporal.py` | 自然语言日记 → 分诊按重要度归档 → 时间推进 → 琐事淡出、要紧事（翻看过的）留存 |
| **B1 隔离** | `story_b1_isolation.py` | 两个用户同库，私密记忆互不可见，边界由 recall 可见性强制 |
| **C1 共享空间** | `story_c1_shared_space.py` | 一家人共写一个 `family` scope，人人可读；私事仍留各自 scope |
| **C2 分享** | `story_c2_sharing.py` | 分诊 agent 把自然语言里的分享意图翻成 `audience`：定向给某人 / 公开 / 私有 |
| **D1 子 agent** | `story_d1_coach.py` | 分诊判断「要不要调度」→ 调真·学习教练子 agent → 它 recall 历史、给建议、ingest 回脑（双向总线） |
| **D2 主动** | `story_d2_proactive.py` | 到期待办 → 心跳 `tick()` → watcher 主动调真·提醒 agent 催办（脑没人问也出手） |
| **E1 综合** | `story_e1_longitudinal.py` | 一个月的真实叙事：积累 + 共享 + 衰减 + 主动提醒，全部一致 |

> 没有 `story_security_*`：安全是对抗性**断言**（跨租户攻击面），天然属于 `tests/`
> （`test_security_multitenant.py`），不是给人读的「故事」。

## 进阶场景一览

| 场景 | 文件 | 它展示什么 |
|---|---|---|
| **全双工的一天** | `fullduplex_life.py` | 全双工闭环一条线：白天杂乱 asr/vision/心率流入被感知器滤噪归档；22:40 夜跑心率 178 → **反射弧在 ingest 这一次调用内出手**（手环立刻听到提醒 + 告警被 page，urgent 重要度绕过勿扰闸），心率持续偏高不重复唠叨（不应期）；同夜一个不紧急念头被策略闸延期到早上；手环下线后脑的话进 outbox 排队、次日重连**按时间序补达**；03:00 调度器叫醒 sleep 把当天原始记录压成 1 条 digest。host 只有 ingest + tick + 设备连/断。**零依赖**（对应 `test_g1`–`test_g4`） |
| **多模态硬件** | `multimodal_life.py` | 录音笔(asr)/眼镜(vision)/手环(sensor:hr)/体脂秤(未接入→死信) 全走**同一个入口信封**，按模态插感知器；「想换工作」的零散提及被 `cortex` 假设层聚成需求假设、证据渐进累积、过阈值才升格；升格触发的主动介入被策略闸拦在勿扰时段、自动延期到次日早上。**零依赖**（感知器是脚本化规则；真实形态换 LLM triage 同一插槽） |
| **课堂视频端到端** | `classroom_video.py` | 消费一台真实外部"视觉设备"（[`../../classroom_eye/`](../../classroom_eye/)，零模型像素统计：座位即匿名身份、运动形态做学习状态代理、全班相对刻度）的信封信号：每学生一个 scope 直接 `bus.ingest` 成 observation（结构化信号不必过 inbox/triage——那是给原始噪声的）→ `HypothesisEngine` 按 attention:low **证据累积**（≥3 个低质量窗口才升格，非单帧定罪）→ 课后报告 = recall 之上的纯函数 → 关注名单经 `PolicyGate` 聚合成 1 条通知给老师。**零依赖** |
| **全量回放 ×N 课** | `classroom_semester.py` | 同一信号源回放 60 节课（口径声明:同分布,验证机制不造数据）：两层假设分口径（窗口级宽口径预警 / 课级 lesson-low ≥3 节严口径干预,第 3 课升格 4 人）;每课 531 窗压缩成 59 条课摘要并遗忘原始窗口;活跃记忆 L52 起恒定 2853 条——**膨胀被遗忘内生地封顶**;60 课仅 3 条通知。低质量学生的课摘要 salience 更高 → 在档 50 vs 47 条,"重要的记得久"可见 |
| **外部接入** | `external_fschool.py` | 总线 `kind="http"` 真往外打：脑调用一个真·外部服务（mock FschoolAI）取数据并 ingest 回灌成一等记忆。换 endpoint 即接真系统 |
| **N 天生活仿真** | `sim_life.py` | 一条真实生活线：①用户 opt-in 关注维度(情绪/健康/目标)steer 归档 ②每天 NL 不断流入实时归档 ③每夜「睡眠整理」压缩/合并/遗忘/重算 ④连续低落时脑主动关心。**混合模式**：默认脚本化 LLM（确定性零网络），`--real` 切真模型 |
| **闭环架构** | `closed_loop.py` | 回答「谁调度/谁触发/如何闭环」：host **只做 ingest + tick**，triage(感知)/scheduler(到点跑 sleep)/reflection(主动关心)全是 brain 的 watcher。外部信号与用户输入同走 ingest→tick→triage；agent 产出 ingest 回脑形成闭环。对照 `sim_life.py`（harness 亲自导演）看差别 |

> **睡眠整理 / 关注 / 主动反思**这些能力在 `integrations/pyagent/`（`consolidate.py`、`focus.py`）里，
> 全是「记忆 + 能力插件 + 心跳」的加法，内核（`brain/`）零改动。

## 共用脚手架

`_agentbrain.py` 提供一个 `Scenario`（一个共享 store + 异步桥 + LLM，按用户发 brain
和分诊 agent），让每个 `story_*.py` 只剩故事本身：`tell(用户, "自然语言…")` +
`show_memory(用户)`。它不是测试，是示例的公共底座。
