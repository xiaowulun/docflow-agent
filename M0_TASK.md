# Codex 任务：M0 — 后端收敛成单一主干

## 0. 先读这些（顺序不能变）
1. `DEVELOPMENT_PLAN.md` 全文——尤其第 2 节主干流、第 3 节 M0、SSE 两层契约。
2. `AGENTS.md` 全文——尤其顶部"当前活跃工作"、"两个质量关卡"、"两分支路由"、末尾"交付与验收协议"。
3. 本指令。

三者冲突时以 `AGENTS.md` 的架构不变量为准（它是唯一架构说明来源）。

## 1. 目标（一句话）
把 `conversation.py` / `chat.py` 里的 **4 条并行文档执行分支**（`document_records` / `pending_file_write` / `office_task_payload` / `office_clarification_payload`）收敛成 **1 条 `orchestrator` 驱动的主干**，对外只暴露一种 SSE 契约。**不做临时 normalize 过渡层，一步到位。**

## 2. 硬约束（违反任一条即验收不通过）
- **路由只有两分支**：`chat` / `document`。研究/检索是 `document` 主干内部可选前置能力，**不得**恢复 `chat_only/research_only/...` 四条并行用户级路径。
- **格式范围**：本轮只收敛并交付 **docx / pptx** 写入闭环。**xlsx / pdf 暂禁写**——保留只读/输入/提取，禁用一切写入路径，且不在能力目录对用户暴露"可生成"。不得让它们残留为绕过确认门的旧执行路径。
- **单一生命周期**：所有会写文件的格式必须走同一条状态机（`created→analyzing→planned→awaiting_confirm→executing→verifying→done/failed/rejected`）。`ConversationAgent` 只做对话 I/O，`OfficeTaskRunner` 只做执行衔接，二者**不得**创建平行的任务生命周期、确认状态或终态。
- **检索按需**：`web_search` 是可选工具，仅在需要最新事实/外部证据/用户明确要求研究时调用。格式转换、基于上传文件的改写**不得**强制联网。
- **两个质量关卡分离**（实现时最容易塞错，重点看 AGENTS.md）：
  - 计划质量门 = 写前/确认前，拦资料与目录质量，不碰文件。
  - 产物 Verifier = 写后/执行后，重读产物校验，返回 `{passed, checks, error?}`；`passed=false` 保留产物供审计，但不得设为当前内容或 done 输出。
- **不得为了少改代码而保留或新增平行分支。**

## 3. 必须先钉死 SSE 两层契约（写代码前先落 schema）
放进 `packages/schemas/`，前端 `chatApi.ts` 与后端出口同引一处：
- **第一层（所有事件）**：`type` / `event_id` / `sequence` / `payload`。
- **第二层（仅 `task_event` 及绑定文档事件，在 `payload` 内）**：`task_id` / `status` / `plan_version` / `execution_path` / `artifact_kind` / `steps[]` / `confirmation_request` / `result`（含 `verification.checks[]`、`output_files[]`）。
- 纯聊天事件（`text` 等）**不携带也不读取**任务字段——是"该层不存在"，不是"字段为空"。禁止补空 `task_id`。
- `error` 事件 `payload` 含 `error` + `error_detail`，不得泛化"执行失败"。
- `sequence` 单调递增，用于断线重连去重/补发；同一 `task_id` 的 `task_event` 按状态机单调推进，重连后能从持久化快照恢复。

## 4. 建议步骤（可自行优化，但每步测试必须绿）
1. 梳理 4 条分支各自的触发点、产出的事件形态、确认/执行/终态处理，写成一份对照表（作为交付报告一部分）。
2. 定 SSE 契约 schema + 测试。
3. 以 `orchestrator.py` 状态机为主干、`task_runtime.py` 为统一运行时入口，把 4 条分支的文档执行逻辑迁移过去。
4. 逐条删除 `conversation.py` / `chat.py` 里被替代的分支逻辑，chat 层只留"对话 I/O + 调用主干"。
5. 全量回归 + 一条真实 office 请求端到端验证。
6. 文档同步：更新 `AGENTS.md` 顶部"技术债现状"段（4 分支/行数 → "已收敛为单一主干"）。

## 5. 验收标准（会逐条对照，任一不满足打回）
- `./.venv/bin/pytest -q` **182 全绿**（新增/改动行为要补测试，不得删断言凑绿）。
- `./.venv/bin/ruff check .` 与 `./.venv/bin/ruff format --check .` 通过。
- SSE 两层契约 schema 已落地，前后端同引一处，有测试覆盖纯聊天事件（无任务字段）与 task_event（有任务字段）两种形态。
- 代码中**不存在**四条并行用户级路径；搜不到绕过状态机的文档写入入口。
- xlsx/pdf 写入路径确已禁用且不对外暴露。
- 一条真实 office 请求（如"生成智能制造行业报告 PPT"）能走完整主干到 `done`。
- `chat.py` 行数显著下降（交付报告给出前后行数）。
- `AGENTS.md` 技术债段已同步。

## 6. 交付报告必须包含（对齐 AGENTS.md 协议）
里程碑归属、改动清单、契约影响、可复现的验证结果（贴命令与输出摘要）、主干合规自查（逐条对照第 2 节硬约束）、遗留风险。**每完成 M0 即停下等验收，不要自行进入 M1。**

## 7. 边界
- 只碰后端 Agent Core / API / schemas / 相关测试。**不动前端 `apps/web`**（那是 M1）。
- 保留并避开用户已有未提交改动；`git diff` 只含本任务修改。
- 不提交 `.env` / 数据库 / `storage/` 产物 / 缓存。
