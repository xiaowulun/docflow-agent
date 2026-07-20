# Codex 任务：M2 — 意图分叉可视化

## 0. 先读这些（顺序不能变）
1. `DEVELOPMENT_PLAN.md` — 第 2 节主干流、第 3 节 M2。
2. `AGENTS.md` — 两分支路由不变量、API/渠道层约束、交付与验收协议。
3. `packages/agent_core/router.py` — **真实路由**：`route_request()` 返回 `RuntimeMode.CHAT` / `RuntimeMode.DOCUMENT`（唯一权威，以代码为准）。
4. `apps/web/src/components/DocFlowWorkspace.tsx` — M1 交付的单文件工作台（`handleSend` 在 ~81 行，子组件 `ConversationPanel`/`PlanCard`/`WorkspaceHeader` 均在此文件内导出）。
5. `apps/web/src/lib/chatApi.ts` — SSE 解析层（`decodeStreamEvent`/`consumeSSE`，已对齐两层 envelope）。
6. 本指令。

## 1. 目标（一句话）
让前端**在视觉上分清两分支**：纯聊天 → 文本回复、**不出任务卡**；office 需求 → 出任务卡、进入任务流。当前 `handleSend` 对两类请求一视同仁，M2 补上这个分叉。

## 2. 真实契约（M2 依赖，以代码为准）
- 后端 `router.route_request()` 决定 `RuntimeMode`：`CHAT` 时**不发** `task_event`；`DOCUMENT` 时会发 `task_event`（经 `_sse()` 包成两层 envelope）。
- 前端已能消费 `text`/`tool_call`/`tool_result`/`task_event`/`done`/`error` 六类事件。
- **判定信号**：本轮是否为文档任务，以"是否收到过 `task_event`"为准——不要在前端自己用关键词猜意图（那是后端 router 的职责，前端猜会与后端分叉不一致）。
- 纯聊天事件不带任务字段，**不得**为其伪造 task_id / 空任务卡。

## 3. 要做的（范围内）
- **闲聊路径**：一轮消息若全程没有 `task_event`，会话区只渲染流式文本（+ 可选的 tool_call/tool_result 提示，例如 web_search）。**不渲染 PlanCard / TaskTrace / 状态徽章的任务态**，`WorkspaceHeader` 保持"准备就绪/对话中"而非任务状态。
- **文档路径**：一旦收到首个 `task_event`，才点亮任务卡（PlanCard 占位可延续 M1 现状）、TaskTrace、`WorkspaceHeader` 的任务状态徽章。
- **过渡要干净**：同一会话先闲聊后转文档任务时，任务 UI 按需出现，不闪烁、不残留上一轮空卡。
- **web_search 提示**：纯聊天里模型若判断需要联网并触发 web_search，用 tool_call/tool_result 事件给一个轻量"正在检索"提示即可（不升级成任务卡）。
- 视觉延续 M1 冷灰蓝主题；文案与 demo 语气一致。

## 4. 范围边界（M2 只做意图分叉的"可视化"）
- **只做**：区分闲聊 vs 文档任务的 UI 呈现、任务 UI 的按需出现/隐藏、web_search 轻提示。
- **不做**（留后续）：目录/章节编排渲染 + 澄清提问闭环(M3)、确认→执行→质量校验接真数据(M4)、真缩略图预览(M5)、上传/反馈/断线重连补发(M6)。
- **不改后端路由逻辑**：`router.py` 的意图判定是既有行为，M2 不动；如发现 router 判错，记进交付报告的"遗留风险"，不在 M2 里改。
- **只碰** `apps/web`。保留并避开用户已有未提交改动。

## 5. 验收标准（逐条对照，任一不满足打回）
- `cd apps/web && npm run build` 通过，无类型错误。
- 发一条闲聊消息（如"你好，帮我解释下什么是 OKR"）：只出文本回复，**无任务卡、无任务状态徽章、无 TaskTrace**。
- 发一条 office 请求（如"帮我做一份 Q3 复盘 PPT"）：收到 task_event 后正确点亮任务卡与状态徽章。
- 同一会话先闲聊再发文档请求：任务 UI 按需出现，无空卡残留、无闪烁。
- 前端未自行用关键词猜意图（判定只依据是否收到 task_event）。
- 纯聊天事件未被伪造 task_id 或空任务卡。

## 6. 交付报告必须包含（对齐 AGENTS.md 协议）
里程碑归属(M2)、改动清单、意图分叉判定依据说明、可复现验证结果（贴 `npm run build` 输出摘要 + 闲聊/文档两条手测路径）、范围自查（逐条对照第 4 节边界，确认没提前做 M3-M6、没改后端）、遗留风险。**完成 M2 即停，等验收，不要自行进入 M3。**

## 7. 提交前
- 不提交 `.env` / 构建产物 / `node_modules`。
- `git diff` 只含本任务修改。
- M2 验收通过后本文件（`M2_TASK.md`）应删除，不长期堆在仓库根目录。
