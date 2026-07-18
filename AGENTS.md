# AGENTS.md

本文件是本仓库中编码 Agent 的工作约定。它补充 `README.md` 与
`ARCHITECTURE.md`，不替代二者。开始修改前，先阅读与任务相关的文档和测试；
当文档与当前代码不一致时，以可运行代码和测试为准，并在改动中同步修正文档。

## 项目定位

DocFlow Agent 是一个以聊天为统一入口、以 Office/PDF 文档处理为核心能力的
本地优先 Agent。系统既支持普通问答和资料收集，也支持生成、修改和校验
`docx`、`xlsx`、`pptx`、`pdf` 等产物。

当前运行时同时存在两类路径：

- 普通聊天、研究和只读操作可走对话式工具调用。
- 会产生或修改文件的任务必须进入受控流程，至少经过计划/写入意图、人工确认、
  确定性执行与结果校验；不得从新的入口或工具绕过确认闸门。

核心原则是：模型负责理解与提出计划，运行时负责状态和策略，工具负责确定性执行，
校验器负责重新读取并确认产物。

### 唯一任务闭环

任何文档生成或修改都必须遵循以下闭环：

`用户输入 -> 路由(chat/document) -> 创建并持久化 Task -> analyzing -> planned ->`
`awaiting_confirm -> executing -> verifying -> done/failed/rejected`

- 信息不足时，Task 进入 `awaiting_confirm` 的 `ambiguity_resolution`，用户补充后回到
  `analyzing`；不得先进入执行计划或创建临时“分析中”任务。
- 所有确认、拒绝、补充、重试、SSE 事件和右侧栏状态必须引用同一个持久化 `task_id`；
  禁止按“最近一个待确认任务”猜测目标。
- OfficeCLI 或其他工具的成功只代表执行成功；只有 Verifier 返回统一的
  `{passed, checks, error?}` 且 `passed=true`，任务才能进入 `done`。
- Verifier 失败时，已经写出的产物可以保留为该 Task 的审计和排障证据；不得自动删除、
  覆盖或隐藏它，但也不得把它设为当前内容、默认交付文件或 `done` 的输出。
- 生成计划也必须经过交付质量闸门：Word 报告不得仅由少量短摘要拼接，PPT 不得仅有
  占位页或稀薄正文；资料或正文不足时应停在澄清/计划阶段，说明缺口，不得交付空壳文件。
- 普通聊天可调用只读工具；一旦拟议操作会产生文件副作用，必须先升级为上述文档 Task，
  不得由对话循环直接写入。
- `ConversationAgent` 是交互适配器，`OfficeTaskRunner` 是执行适配器；二者不得创建
  平行的任务生命周期、确认状态或终态。
- 会话必须持久化当前内容绑定（`active_content_id`）。后续“这份、整理成 Word、减少表格”等
  请求先解析其指向的内容对象，再判断编辑、导出、新建或澄清；不得把整句后续指令提取为新主题。
- 内容上下文判定可使用 LLM，但只能在运行时提供的同会话候选内容中选择；明确新建信号可解绑，
  不确定时保持绑定并澄清，不能静默新建或跨会话引用。
- 对当前内容的修订在确认前只能保存在 Task 计划中。执行产物通过 Verifier 后才成为新的当前内容；
  原草稿不得因未校验的导出而被覆盖。
- Task、计划、确认记录、执行结果、产物路径和校验结果必须可恢复地持久化；内存缓存不能
  成为唯一事实来源。

## 先了解这些位置

- `apps/api/app/main.py`：FastAPI 入口和路由装配。
- `apps/api/app/routers/`：HTTP/SSE 接口；保持薄层，不放业务编排。
- `apps/api/app/services/`：会话、文件、文档及飞书适配服务。
- `apps/web/`：Next.js 前端；聊天 UI 是主要控制面。
- `packages/agent_core/conversation.py`：统一对话循环和流式事件协议。
- `packages/agent_core/orchestrator.py`：结构化文档任务的生命周期编排。
- `packages/agent_core/state_machine.py`：合法状态迁移。
- `packages/agent_core/confirmation_gate.py`：人工确认策略。
- `packages/agent_core/tools/builtin.py`：模型可调用的内置工具及文件写入能力。
- `packages/agent_core/office_request_resolver.py` 与
  `office_task_runner.py`：Office 请求识别和执行衔接。
- `packages/tooling/officecli/`：OfficeCLI 的 Python 封装和版式能力。
- `packages/schemas/`：跨层数据契约；优先复用 Pydantic 模型，不传播临时字典。
- `tests/`：按核心、服务、schema、tooling 和 API 分层的回归测试。
- `templates/office/`：受版本控制的 Office 模板。
- `storage/`：运行时会话、上传和输出；通常不是源码，不要提交用户产物。

需要理解或定位代码时，如果仓库根目录存在 `.codegraph/`，先使用
`codegraph explore "<问题或符号>"`，再按需使用 `rg` 和局部文件读取。

## 架构边界

### API 与渠道层

- 路由只负责输入校验、调用服务、流式响应和错误映射。
- Web、飞书以及未来渠道共享同一核心能力；不要把工作流规则写死在渠道适配器中。
- 修改 SSE 事件、消息 metadata 或 API schema 时，同时检查前端解析和相关 API 测试。
- 聊天输入框以 Enter 发送；输入法组合输入、候选词确认及其兼容 keycode 期间不得触发发送。
- 右侧任务栏仅展示同一持久 `task_id` 的任务事件；计划、执行、校验和终态应能在刷新后从
  会话持久化数据恢复，不能依赖临时 UI 状态或推断出的假任务。

### Agent Core

- 状态必须通过状态机迁移，不要直接制造无法恢复的中间状态。
- `awaiting_confirm` 至少区分计划审阅、风险操作和歧义消解等语义；保留确认记录。
- 写入、覆盖、删除、导出等副作用必须显式可见、可追踪，并在执行前满足确认策略。
- 不要引入无限自由循环；对话工具循环必须有明确的迭代上限和失败出口。
- 工具错误应保留可诊断信息，不要只返回泛化的“执行失败”。

### Tooling 与文档产物

- 优先扩展稳定的能力封装；只有封装未覆盖时才使用 `office_command` 透传原生命令。
- 所有文件路径必须限制在当前会话/任务允许的输入输出范围内，避免跨会话读取或修改。
- 工具返回结构化结果，包括产物路径、关键统计、校验结果和可操作的错误信息。
- 文档生成后应重新读取或调用 OfficeCLI 校验；“命令成功”不等于“产物正确”。
- 不要在测试中覆盖 `templates/office/` 的基准模板；临时产物使用 pytest 临时目录。

### 数据与配置

- 配置统一从 `config.py` / 环境变量读取，不要在业务模块硬编码密钥、模型地址或本机路径。
- 不读取、打印或提交 `.env` 中的密钥；新增配置时同步更新 `.env.example`。
- 会话、任务、确认和文档记录变更应保持向后兼容，或提供明确迁移策略。
- 正常审计记录应追加写入，避免静默覆盖历史执行信息。

## 开发方式

环境要求：Python 3.11+、Node.js 18+，以及可用的 `officecli`。

```bash
make dev                         # 安装 Python 开发依赖
cd apps/web && npm install       # 安装前端依赖
make run-api                     # 启动 API（默认 8000）
cd apps/web && npm run dev       # 启动 Web（默认 3000）
```

改动时遵循现有风格：

- Python 使用类型标注，行宽 100，遵循 Ruff 的 `E/F/I/UP` 规则。
- 共享输入输出优先定义为 Pydantic schema；不要在多个层级复制同一字段约定。
- React/TypeScript 保持现有组件与 API 封装边界，避免在展示组件中复制后端状态逻辑。
- 注释解释约束和原因，不复述代码；面向用户的文案保持中文一致性。
- 修改行为时先找最近的现有测试，并补覆盖成功、拒绝/失败和边界路径的回归用例。

## 验证要求

先运行与改动最相关的最小测试，再做完整检查。推荐命令：

```bash
./.venv/bin/pytest tests/test_agent_core/test_confirmation_flow.py -q
./.venv/bin/pytest tests/test_api/test_chat_router.py -q
./.venv/bin/pytest tests/test_tooling -q
./.venv/bin/pytest -q
./.venv/bin/ruff check .
./.venv/bin/ruff format --check .
cd apps/web && npm run build
```

注意：`make lint` 会执行 `ruff format .` 并修改文件；只想验证时使用上面的
`ruff check` 和 `ruff format --check`。

验证应与风险匹配：

- 状态机、确认或写入流程变更：覆盖确认、拒绝、恢复、失败和重复请求。
- schema 或持久化变更：运行 schema 与 service 测试，并验证已有数据的兼容性。
- OfficeCLI 封装或模板变更：运行对应 tooling 测试并实际校验生成文件。
- SSE/API 事件变更：运行 API 测试和前端构建，确认事件消费者同步更新。
- 纯文档改动：检查命令、路径和描述与仓库当前状态一致。

如果某项检查依赖未配置的 API key、OfficeCLI、Redis 或外部服务，明确记录未运行项、
原因和已经完成的替代验证，不要声称全部通过。

## 提交前检查

- 改动没有绕过人工确认、状态机、会话隔离或产物校验。
- 没有提交 `.env`、数据库、上传文件、生成文档、会话数据、缓存或构建产物。
- 新配置已加入 `.env.example`，新行为已补测试，架构变化已同步相关文档。
- `git diff` 中只包含本任务需要的修改；保留并避开用户已有的未提交改动。
- 最终说明列出修改内容、验证结果，以及仍需人工或外部环境确认的事项。
