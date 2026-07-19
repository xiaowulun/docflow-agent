# Codex 任务：M1 — 前端骨架（demo → React）

## 0. 先读这些（顺序不能变）
1. `DEVELOPMENT_PLAN.md` — 第 2 节主干流、第 3 节 M1、SSE 两层契约。
2. `AGENTS.md` — API/渠道层约束、交付与验收协议。
3. `packages/schemas/sse.py` — **M0 已落地的真实 SSE 契约**（唯一权威，以代码为准，不凭文档想象字段）。
4. `apps/web/src/lib/chatApi.ts` — 现有前端数据层。
5. `apps/web/public/docflow-editorial-concept.html` — 视觉与交互蓝本。
6. 本指令。

## 1. 目标（一句话）
用 `docflow-editorial-concept.html` 的视觉语言，把 `apps/web/src` 现有米色三栏重构成新的冷灰蓝工作台**骨架**，接通"列会话 + 发消息 SSE 回流"，**视觉 = demo**。只搭骨架与数据接线，不做深度链路（意图分叉/澄清/确认执行是 M2-M4）。

## 2. 开工第一步：对齐 SSE 契约（否则后面全错）
后端 M0 已把 SSE 改成**两层 envelope**（见 `packages/schemas/sse.py`）：

- **envelope（所有事件）**：`type` / `event_id` / `sequence` / `payload`。
- **`task_event` 的 payload（`TaskEventPayload`）**：`task_id` / `status` / `plan_version` / `execution_path` / `artifact_kind` / `steps[]` / `confirmation_request` / `result`。
- **`error` 的 payload**：必含 `error` + `error_detail`。
- `text` / `tool_call` / `tool_result` / `done` 的 payload 不带任务字段。

但前端 `chatApi.ts` 的 `StreamEvent`（约 300 行）**仍是旧扁平结构**（`{type:"task_event", task}`），与新 envelope 不一致。**M1 必须先把前端解析层对齐到真实 envelope**：
- `StreamEvent` / SSE 解析改为读 `{type, event_id, sequence, payload}`，`task_event` 从 `payload` 取任务字段。
- 纯聊天事件（`text` 等）**不得读取任务字段**——payload 里本就没有，不要补空 `task_id`。
- 用 `sequence` 做去重/顺序校验（断线重连补发在 M6，M1 先保证单调消费不乱序）。
- 字段名严格以 `sse.py` / `task.py` 真实定义为准（例如产物路径在后端 Task 上是 `output_paths`，`result` 内结构以真实返回为准；不要照搬旧 memory 里的字段名）。

## 3. 组件树（demo 拆分）
```
DocFlowWorkspace
├── AppDock          导航（SVG 图标，非几何字符）
├── DocumentLibrary  ← 会话列表 + session.contents
├── WorkspaceHeader  面包屑 + 状态徽章
├── ConversationPanel← 消费 SSE：text/tool_call/tool_result
├── TaskTrace        ← task_event.payload.steps[]（骨架渲染即可，实时走位是 M4）
├── PlanCard         占位（confirmation_request 渲染细节留 M2/M3）
├── QualityPanel     占位（verification.checks 接线留 M4）
├── ArtifactPreview  文件卡片 + 下载按钮（真缩略图是 M5）
└── Composer         输入框 + 发送（Enter 发送；输入法组合期不得触发）
```
- demo 里运行时 `createElement` 的 slide 逻辑 → React `.map()` + `useRef`/`IntersectionObserver`，不照搬 DOM 操作。
- 复用现有 `chatApi.ts` 的既有类型与请求函数，不重写数据层（只对齐 SSE 解析那一处）。

## 3.5 主题
- 冷灰蓝 `#eef0f0` + 主蓝 `#315bd7` **全面替换**现有米色 `#f7f1e8`，落进 Tailwind config。
- demo 遗留小瑕疵顺手修：header 文案与轨迹状态措辞统一；页码/页数不自相矛盾。

## 4. 范围边界（M1 只做骨架）
- **只做**：组件树落地、主题替换、SSE 解析对齐、列会话、发消息能回流并渲染文本/工具事件、文件以卡片+下载呈现。
- **不做**（留后续里程碑）：意图分叉可视化(M2)、澄清提问闭环(M3)、确认→执行→质量校验接真数据(M4)、真缩略图预览(M5)、上传/反馈/断线重连(M6)。
- **只碰** `apps/web`。不动后端。保留并避开用户已有未提交改动。

## 5. 验收标准（逐条对照，任一不满足打回）
- `cd apps/web && npm run build` 通过，无类型错误。
- SSE 解析层已对齐 `sse.py` 两层 envelope；有一处证明纯聊天事件不读任务字段、task_event 从 payload 取字段。
- 新界面视觉 = demo（冷灰蓝主题，无残留米色 `#f7f1e8`）。
- 能列出真实 session、发一条消息、SSE 文本/工具事件正常回流渲染。
- 文件以卡片+下载呈现（不报错，不假装有缩略图）。
- Enter 发送且输入法组合输入期间不误触发。
- 旧米色三栏组件已替换或明确隔离，不与新骨架并存产生歧义。

## 6. 交付报告必须包含（对齐 AGENTS.md 协议）
里程碑归属(M1)、改动清单、SSE 契约对齐说明（前后字段映射）、可复现验证结果（贴 `npm run build` 输出摘要 + 截图或手测步骤）、范围自查（逐条对照第 4 节边界，确认没提前做 M2-M6）、遗留风险。**完成 M1 即停，等验收，不要自行进入 M2。**

## 7. 提交前
- 不提交 `.env` / 构建产物 / `node_modules`。
- `git diff` 只含本任务修改。
- M1 验收通过后本文件（`M1_TASK.md`）应删除，不长期堆在仓库根目录。
