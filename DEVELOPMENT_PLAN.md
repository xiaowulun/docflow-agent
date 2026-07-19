# DocFlow Agent 开发规划

> 本文是当前重构的唯一对齐基准。前端、后端、验收标准三者以本文的"主干流"为准。
> 最后更新：2026-07-17

## 0. 一句话目标

把已经存在的后端积木，收敛成**一条从"用户输入"到"交付 Office 文件"的干净主干流**，
并用 `docflow-editorial-concept.html` 的视觉语言重构前端，只对这一条主干编程。

不是从零建，也不是简单接线，而是**收敛 + 重构**。

## 1. 现状核实结论（已实测，非假设）

| 维度 | 结论 | 证据 |
| --- | --- | --- |
| 测试 | 全绿 | `make test` → 182 passed |
| OfficeCLI | 真装、真跑 | `officecli v1.0.139`，`create_files/` 有 7-18 真实产物 |
| 状态机 | 干净规范 | `orchestrator.py` 七态 + human gate + 审计 + 快照恢复 |
| 意图分类 | 已有 | `router.py` + `document_intent.py`（规则 + LLM 混合） |
| 联网检索 | 已有 | `builtin.py` `web_search`（Tavily） |
| 目录编排 | 已有 | `document_planning.py` `SemanticDocumentPlan.sections` |
| 信息不足提问 | 已有 | `orchestrator.start_ambiguity_document` + `missing_information` |
| 质量校验 | 已有 | `verifier.py` → `verification.checks[]` |
| 成品预览渲染 | **缺** | 有文件、有下载，但无页面级缩略图 |

**核心问题**：积木齐全，但被 `conversation.py`（3436 行）和 `chat.py`（1374 行）里
**4 条并行文档执行分支**各自拼装了一遍，没有统一主干：
- `document_records`（上传文件触发）
- `pending_file_write`
- `office_task_payload`
- `office_clarification_payload`

git status 里的新文件（`document_intent.py` / `document_planning.py` /
`office_request_resolver.py` / `task_runtime.py` / `office_task_runner.py`）
是"把积木收敛回干净模块"的半成品，尚未收尾。

## 2. 目标主干流（唯一契约）

这张图 = 后端收敛目标 = 前端 task_event 契约 = 验收标准，三者统一。

```
用户输入
  │
  ▼
[intent] 意图分类
  │
  ├── 纯聊天 ──▶ 模型自行判断是否需要 web_search ──▶ 文本回复
  │              (execution_path = chat_only，不产生 task 卡片)
  │
  └── office 需求
        │
        ▼
   [research?] 按需检索：仅当需要最新事实 / 外部证据 / 用户明确要求研究时
        │        才调 web_search；格式转换、基于上传文件的改写等不联网
        ▼
   [outline] 编排章节目录 (SemanticDocumentPlan.sections)
        │
        ├── 信息不足 ──▶ [clarify] 向用户提问
        │                (awaiting_confirm, kind = ambiguity_resolution)
        │                      └── 用户补充 ──▶ 回到 outline
        ▼
   [await_confirm] 展示计划目录，等用户确认
        │           (awaiting_confirm, kind = plan_review)
        │
        用户确认
        ▼
   [execute] officecli 按 docx / pptx 生成
        │
        ▼
   [verify] 质量校验 (verification.checks[])
        │
        ▼
   [done] 交付文件 + 预览缩略图
```

### 关键设计决策（已拍板）

1. **M0 一步到位**：把 4 条分支重构合并成单一 orchestrator 主干，删除 chat 层重复逻辑。
   不做临时 normalize 过渡层。**代价**：动核心代码有回归风险，182 个测试全程护航，
   任何一步测试变红先修复再继续。
2. **联网检索按需触发，不是主干必经步骤**：无论聊天还是 office 任务，`web_search`
   都是可选工具。仅在需要最新事实、外部证据，或用户明确要求研究/调研时才检索；
   闲聊、常识问题、格式转换、基于上传文件的改写等一律不强制联网。
   （对应 `execution_path`：不检索的文档任务走 `document_from_context`，
   检索后再生成的走 `research_then_document`——两者都是同一条主干内部的分支，
   不是并行的独立路径。）

## 3. 里程碑

### M0 — 后端收敛成单一主干 ⭐（最先做，一步到位）

**目标**：4 条并行执行分支 → 1 条 orchestrator 驱动的主干流。

- 梳理 4 条分支各自产出什么，确认可合并点。
- 以 `orchestrator.py` 的状态机为唯一主干，`task_runtime.py` 作为统一运行时入口。
- 把 `conversation.py` / `chat.py` 里的文档执行逻辑迁移/删除，chat 层只负责
  "对话 I/O + 调用主干"，不再自己拼装执行流程。
- **路由只有两分支**：`chat` 与 `document`。研究（检索）不是独立路由分支，
  而是 `document` 主干内部的可选前置能力（对应 `research_then_document` /
  `document_from_context` 两个 `execution_path`）。不得恢复四条并行用户级路径。

**M0 硬约束——格式范围（已拍板）**：

- 本轮只收敛并交付 **docx / pptx** 的写入闭环。
- **xlsx / pdf 暂时禁写**：保留其只读 / 输入 / 文本提取能力，但禁用任何写入 /
  生成路径，且不在能力目录中对用户暴露"可生成"。目的是防止它们成为绕过确认门
  的旧执行路径遗留。
- 约束表述为：**所有会写文件的既有格式，都必须走同一条生命周期**；docx/pptx
  走完整主干，xlsx/pdf 在收敛期间一律不提供写入。

**M0 必须先定义稳定的 SSE 契约**（前后端唯一依据，先钉死再实现）。
契约是**两层**的——不是所有事件都有 Task（纯聊天没有），因此任务字段只属于任务类事件：

- 事件类型集合：`text` / `tool_call` / `tool_result` / `task_event` / `done` / `error`。
- **第一层——所有 SSE 事件的通用 envelope**：`type`、`event_id`、`sequence`、`payload`。
  这四个字段每个事件都必须有，与是否存在 Task 无关。
- **第二层——仅 `task_event`（及与其绑定的文档事件）的任务字段**，放在 `payload` 内：
  `task_id`、`status`（对齐状态机七态）、`plan_version`、`execution_path`、
  `artifact_kind`、状态快照 `steps[]`、`confirmation_request`、`result`
  （含 `verification.checks[]`、`output_files[]`）。
  纯聊天事件（`text` 等）不携带、前端也不得读取这些任务字段——不是"字段为空"，
  是"该层不存在"。禁止前后端各自给纯聊天事件补空 `task_id`/`status`。
- 错误字段：`error` 事件的 `payload` 统一含 `error` + `error_detail`，不得用泛化
  "执行失败"掩盖工具错误。
- 重连与幂等：`sequence` 单调递增用于断线重连去重与补发；同一 `task_id` 的
  `task_event` 按状态机单调推进，重连后能从持久化快照恢复当前态，不依赖临时 UI 状态；
  重复确认请求需幂等。
- 契约落成一份 schema（复用 `packages/schemas/`），前端 `chatApi.ts` 与后端出口
  同引一处，禁止各自推断。

- **文档同步**（收敛完成后一并做，防止文档与代码打架）：
  - 更新 `AGENTS.md` 顶部"技术债现状"段：4 条分支/行数描述改为"已收敛为单一主干"。
  - `AGENTS.md` 的架构不变量（两分支路由、计划质量门 vs 产物 Verifier）是唯一
    架构说明来源；收敛后如与代码不符则同步修正。
- **验收**：182 个测试全绿；`task_event` 契约 schema 落地且前后端同引；一条真实
  office 请求走完整主干；chat.py 显著瘦身；`AGENTS.md` 已同步为收敛后状态。

### M1 — 前端骨架（demo → React）

- `docflow-editorial-concept.html` 拆成组件树：
  `DocFlowWorkspace / AppDock / DocumentLibrary / WorkspaceHeader /
   ConversationPanel / TaskTrace / PlanCard / QualityPanel / ArtifactPreview / Composer`
- demo 里运行时 `createElement` 的 slide 逻辑 → `.map()` + `IntersectionObserver`。
- 冷灰蓝主题 `#eef0f0` + `#315bd7` **全面替换**现有米色 `#f7f1e8`（Tailwind config）。
- 复用现有 `chatApi.ts` 数据层，不重写。
- **验收**：新界面能开、列真实 session、发消息 SSE 回流；视觉 = demo。

### M2 — 意图分叉可视化

- 纯聊天：web_search（如模型判断需要）→ 文本回复，**不出任务卡**。
- office 需求：出任务卡，进入主干流。
- **验收**：闲聊不产生任务卡；office 请求正确进入任务流。

### M3 — 目录编排 + 澄清提问闭环 ⭐（最看重的一环）

- `outline` 章节目录渲染成 `PlanCard`。
- 信息不足时前端渲染"Agent 向你提问"，用户补充回传，回到 outline。
- 对齐 `kind = ambiguity_resolution` 的 awaiting_confirm 状态。
- **验收**：给一个信息不足的请求，Agent 真的反问；补充后目录重新生成。

### M4 — 计划确认 → 执行 → 质量校验

- `PlanCard` 的"确认并生成"走 `POST .../confirm/stream`。
- `TaskTrace` 跟状态机实时走位（不再用 demo 写死的时间轴）。
- `QualityPanel` 5 行 checklist 接真实 `verification.checks[]`，失败显示 detail。
- **验收**：确认后真进 executing → verifying → done；校验失败面板真实反映。

### M5 — 成品预览（服务端转 PNG 缩略图）

- `brew install --cask libreoffice`（约 800MB，冷启动 1-3s，还原度非像素级）。
- 新增预览服务：`soffice --convert-to pdf` → `pdftoppm`（已装）→ PNG，缓存到 `storage/`。
- 新增接口：`GET /chat/sessions/{sid}/contents/{cid}/preview?page=N`。
- `ArtifactPreview` 用真实缩略图替换假 slide；pptx 走 16:9，docx 走 A4。
- **降级兜底**：M1-M4 期间及未装 LibreOffice 时，预览用"文件卡片 + 下载按钮"。
- **验收**：右侧显示真·生成文件的真·页面图。

### M6 — 收尾闭环

- 文件上传迁进 Composer 附件按钮。
- 反馈闭环（helpful/inaccurate/formatting）接 `POST .../feedback`。
- 空态、错误态、SSE 断线重连、`getTaskStatus` 轮询兜底。
- 清理旧组件（米色三栏）和 `public/*.html` 概念稿。

## 4. 排序理由

- M0 最先：先把地基收敛干净，前端才不会替后端的乱扛复杂度、重蹈 chat.py 覆辙。
- M5 预览排后：有 LibreOffice 依赖 + 还原度风险，全程有下载兜底，不阻塞主链路。
- North Star：一条"智能制造行业报告 PPT"真实链路端到端跑通 = 全绿。

## 5. 风险登记

| 风险 | 应对 |
| --- | --- |
| M0 动核心代码回归 | 182 测试全程护航；测试红先修再继续；小步提交 |
| LibreOffice 版式还原度 | 定位为"缩略图预览"，非精确预览；保留下载原件 |
| SSE 断线 | M6 加重连 + 轮询兜底 |
| 主题色全替换波及面广 | 用 CSS 变量集中管理，一处改全局生效 |
