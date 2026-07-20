# Codex 任务：M4 — 确认 → 执行 → 质量校验（接真数据）

## 0. 先读这些（顺序不能变）
1. `DEVELOPMENT_PLAN.md` — 第 2 节主干流、第 3 节 M4。
2. `AGENTS.md` — 状态机不变量、两个质量关卡（计划质量门 vs 产物 Verifier）、交付与验收协议。
3. `packages/agent_core/confirmation_gate.py` — `build_plan_review_request()`（plan_review 真实结构）。
4. `packages/agent_core/verifier.py` — `verify_results()` 真实返回 `{passed, checks:[{name,passed,detail}]}`。
5. `apps/api/app/routers/chat.py` — `_build_task_steps()`（~1085）、`_build_live_task_event()`（~1044）、result/verification 填充。
6. `apps/web/src/components/DocFlowWorkspace.tsx` — M1-M3 工作台：`TaskTrace`(~362)、`PlanCard`(~406，plan_review 仍占位)、`QualityPanel`(~483，占位)。
7. `apps/web/src/lib/chatApi.ts` — 类型 + `confirmSessionTaskStream()`。
8. 本指令。

## 1. 目标（一句话）
把"确认计划 → 执行 → 质量校验"这一段从占位接成**真数据**：plan_review 完整确认卡、执行阶段 TaskTrace 实时走位、QualityPanel 展示真实校验明细。后端通路已就绪，M4 主要是**前端接真数据**，不改后端。

## 2. 真实契约（M4 依赖，以代码为准）
- **plan_review 确认卡**：`task_event.confirmation_request`，
  `kind="plan_review"`、`options=["approve","reject","revise"]`、
  `details = {plan_id, action_count, actions:[描述...], uncertainties:[...]}`、
  `resume_from="plan_execution"`。（见 `build_plan_review_request`）
- **答复回传**：复用 M3 已用的 `confirmSessionTaskStream(sessionId, taskId, confirmed, userInput)`。
  - approve → `confirmed=true`, userInput 空。
  - reject → `confirmed=false`, userInput 空。
  - revise → `confirmed=true` + userInput 带修订意见（后端据此重规划，行为以后端为准；若后端对 revise 处理有限，记入遗留风险，不在 M4 改后端）。
- **执行进度**：`task_event.steps`（后端 `_build_task_steps(status)` 按状态生成，
  形态 `{label, status: done|active|pending|failed, detail?}`）随状态机
  `executing → verifying → done/failed` 推进。TaskTrace 已渲染 steps，M4 确认其随真实状态实时走位。
- **质量校验**：`task_event.result.verification = {passed, checks:[{name, passed, detail}]}`；
  产物在 `result.output_files`。`passed=false` 时保留产物、明示失败，不得当成 done 成功交付
  （对齐 AGENTS.md：产物 Verifier `passed=false` 不设为默认交付）。

## 3. 要做的（范围内）
- **plan_review 确认卡**（`PlanCard`）：渲染 `message` + `details.actions` 步骤列表 +
  `details.uncertainties`（若有）；提供 approve / reject / revise 三个动作，revise 带输入框。
  三个动作分别按第 2 节回传。
- **执行阶段 TaskTrace**：确认 `steps` 随 executing→verifying→done/failed 实时更新，
  active/done/failed 状态视觉正确；失败步骤明确标红。
- **QualityPanel 接真数据**：读 `result.verification.checks`，逐条展示 name + passed + detail；
  顶部汇总 `passed`。`passed=false` 时明确呈现"校验未通过"，并仍列出产物但标注未通过，
  不伪装成成功。移除"校验明细将在 M4 接入"占位。
- **终态呈现**：done → 产物可下载（复用 M1 ArtifactPreview）；failed → 显示 error/error_detail，
  产物若存在则标注"未通过校验，仅供审计"。
- 视觉延续冷灰蓝主题；与 M2 分叉、M3 澄清卡不冲突（plan_review 与 ambiguity 互斥呈现）。

## 4. 范围边界（M4 做确认→执行→校验的真数据接入）
- **只做**：plan_review 确认卡、执行 TaskTrace 实时走位、QualityPanel 真实校验、终态产物/失败呈现。
- **不做**（留后续）：真缩略图/成品预览渲染(M5，M4 的产物仍是卡片+下载)；上传附件、任务反馈、断线重连补发(M6)。
- **不改后端**：确认/执行/校验/steps/verification 通路均已存在。若发现后端 revise 处理、
  steps 粒度或 verification 内容不足，记入交付报告"遗留风险"，不在 M4 改后端。
- **不误接管**：ambiguity_resolution 仍归 M3 的卡；M4 只接 plan_review。
- **只碰** `apps/web`。保留并避开用户已有未提交改动。

## 5. 验收标准（逐条对照，任一不满足打回）
- `cd apps/web && npm run build` 通过，无类型错误。
- 一条真实 office 请求走到 planned：plan_review 确认卡正确渲染 actions + uncertainties + 三动作。
- approve：任务进入 executing，TaskTrace 随 executing→verifying→done 实时走位，产物可下载。
- reject：任务停止，UI 正确反映 rejected。
- revise：带修订意见回传，任务据后端行为继续（行为差异记入报告）。
- QualityPanel 展示真实 `verification.checks`（name/passed/detail + 汇总），占位文案已移除。
- 构造一个 `verification.passed=false` 的场景：UI 明示未通过、产物标注"未通过校验"，未伪装成成功交付。
- plan_review 与 ambiguity_resolution 互斥呈现，未互相误接管。

## 6. 交付报告必须包含（对齐 AGENTS.md 协议）
里程碑归属(M4)、改动清单、确认→执行→校验的数据流说明、可复现验证结果（贴 `npm run build` 输出摘要 + approve/reject/revise + passed=false 手测路径）、范围自查（逐条对照第 4 节边界，确认没提前做 M5-M6、没改后端、没误接管 ambiguity）、遗留风险（尤其后端 revise/steps/verification 的不足）。**完成 M4 即停，等验收，不要自行进入 M5。**

## 7. 提交前
- 不提交 `.env` / 构建产物 / `node_modules`。
- `git diff` 只含本任务修改。
- M4 验收通过后本文件（`M4_TASK.md`）应删除，不长期堆在仓库根目录。
