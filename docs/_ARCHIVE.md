# ⚠️ 历史归档 — 这些文档描述的是已废弃的架构

**本目录中的文档不反映当前代码。** 它们描述的是重构前的一套
**Supabase + TypeScript 多 schema** 系统（`neuro.*` / `brain.*` / `agents.*` /
`fschool.*`，几十张表，外加知识图谱 / 因果推断 / 预测引擎等组件）。

那套系统连同它的 TypeScript `src/` 已经移除。当前内核是 `brain/`：
**5 个文件、2 张表（`memory` + `capability`）、核心零依赖**。两者不是一回事。

## 旧概念 → 当前对应

| 这些文档里的旧说法 | 当前内核里的实际情况 |
|---|---|
| `brain.signals` / `neuro.memory` / `neuro.patterns` 等几十张表 | 一张 `memory` 表，`kind` 区分类型，`body` 是 JSONB |
| 知识图谱 / 因果引擎 / 预测引擎（内置组件） | **派生层**：recall 之上的纯函数，可整体重算，不在内核里 |
| Supabase 项目 `qiolhlvqfzujnkwnymft` / `SUPABASE_URL` | `Store` 接口：`InMemoryStore` 或 `PostgresStore`，无 Supabase 依赖 |
| FschoolAI / Reggie 数据迁移、生产数据 | 与当前开源内核无关；属历史运营记录 |

## 为什么保留而不删除

`docs/` 与 `strategy/` 里仍有**产品愿景、商业计划、数据主权设计**等不可从代码
再生的思考，作为历史/愿景参考保留（详见 `strategy/_ARCHIVE.md`）。本目录这三篇
（CURRENT_ARCHITECTURE / ECOSYSTEM_DEVELOPER_GUIDE / MIGRATION_VERIFICATION_REPORT）
偏旧架构与一次性迁移记录，价值最低，但同属历史，一并保留。

**当前架构请看：根目录 `README.md` + `brain/` + `integrations/pyagent/`。**
完整历史在 git log 中。
