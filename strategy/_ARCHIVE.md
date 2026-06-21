# ⚠️ 历史归档 — 愿景/商业文档，但其假设的代码架构已废弃

**先分清两类内容：**

- **产品 / 商业 / 愿景**（本目录大多数文件）：pitch、build plan、ecosystem
  overview、data ownership、two-company plan 等。这些是不可从代码再生的战略思考，
  **作为历史与愿景参考保留**——它们仍可能启发未来设计。
- **代码架构假设**（散落在上述文档，以及 `DATABASE_REPO_AUDIT.md` /
  `NEUROOS_DATABASE_SCHEMA.md`）：这些假定一套 **Supabase + TypeScript 多 schema**
  系统（`neuro.*` / `brain.*` 几十张表、内置知识图谱 / 因果 / 预测引擎）。
  **这部分已废弃。**

## 当前代码的实际形态

当前内核是 `brain/`：**5 个文件、2 张表（`memory` + `capability`）、核心零依赖**。
重构前的 TypeScript `src/` 已移除。文档里出现的多 schema 数据库、内置智能引擎，
在当前内核里要么是**派生层**（recall 之上的纯函数，可重算，不在内核），要么不存在。

读这些文档时：**把"架构/数据库/引擎"当历史，把"愿景/商业/产品判断"当参考。**

## 为什么保留而不删除

删除会销毁不可再生的战略材料，且不可逆。真正要避免的是有人（或某个 LLM）误以为
这里描述的多表架构是现状——本说明即为消除这一误导。如确需精简，git log 保有完整历史。

**当前架构请看：根目录 `README.md` + `brain/` + `integrations/pyagent/`。**
