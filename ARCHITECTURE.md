# DocFlow Agent Architecture

## 1. Goal

DocFlow Agent is a local-first, chat-driven document agent for structured Office/PDF workflows.

Its core goals are:

- Use chat as the single user entry point
- Handle general Q&A and research requests without forcing document output
- Process `Word`, `Excel`, and `PDF`
- Analyze input automatically
- Generate a structured execution plan
- Require human confirmation for risky or write actions
- Execute through deterministic tools
- Verify outputs after execution
- Track the full execution trail with audit events
- Extend capabilities later through native tools and MCP integrations

This project does not expose separate user-facing agents for "chat" and "document".
It uses a unified chat entry, then chooses one of several execution paths:

- `chat_only`
- `research_only`
- `document_from_context`
- `research_then_document`

For document-producing tasks, the primary runtime is still a controlled state machine.

## 2. Design Principles

- State machine first: task flow must be explicit, inspectable, and interruptible
- Human gate first: write operations and risky actions must pause for confirmation
- Deterministic execution: models propose plans, tools perform concrete actions
- Capability abstraction: planner sees stable capabilities, not raw tool internals
- Audit by default: every major transition and tool call becomes an event
- Native-first core: local document workflows stay in-process and strongly controlled
- MCP as extension: external systems are connected through adapters, not embedded in the core

## 3. Final Architecture

```text
                +-----------------------------------+
                |           API / Channel           |
                | FastAPI / Web / future Bot layer  |
                +------------------+----------------+
                                   |
                +------------------v----------------+
                |        Runtime Orchestrator       |
                |   task lifecycle + state machine  |
                +--------+---------------+----------+
                         |               |
              +----------v-----+   +-----v----------+
              | Analyzer/Router |   | Confirmation   |
              | classify intent |   | Human Gate     |
              | inspect files   |   | policy checks  |
              +----------+------+   +-----+----------+
                         |                |
                         +--------+-------+
                                  |
                       +----------v----------+
                       | Planner             |
                       | structured plan     |
                       | uncertainty output  |
                       +----------+----------+
                                  |
                       +----------v----------+
                       | Executor            |
                       | capability calls    |
                       +----------+----------+
                                  |
                       +----------v----------+
                       | Verifier            |
                       | output checks       |
                       +----------+----------+
                                  |
                +-----------------v------------------+
                |        Capability Registry         |
                | schema + policy + routing metadata |
                +-------------+-------------+--------+
                              |             |
                +-------------v--+   +------v---------------+
                | Native Adapters |   | MCP Client Adapters |
                | office/pdf/ocr  |   | email/web/db/etc.   |
                +-------------+---+   +------+--------------+
                              |              |
                    +---------v----+   +-----v--------------+
                    | OfficeCLI     |   | External MCP       |
                    | PDF / OCR     |   | servers/services   |
                    +---------------+   +--------------------+

                +-------------------------------------------+
                | Audit/Event Store + Artifact/Task Store   |
                +-------------------------------------------+
```

## 4. Layer Responsibilities

### 4.1 API / Channel Layer

Responsibilities:

- Receive task requests
- Upload and download files
- Show plan previews
- Accept confirmation or rejection
- Query task status and audit trail

Examples:

- `apps/api/app/main.py`
- `apps/api/app/routers/tasks.py`
- `apps/api/app/routers/files.py`
- `apps/web/`

This layer should not contain business workflow logic.

### 4.2 Runtime Orchestrator

Responsibilities:

- Own task lifecycle
- Enforce valid state transitions
- Trigger analysis, planning, execution, and verification
- Pause on confirmation-required states
- Emit audit events on every major step

This is the true system core.

Important clarification:

- Chat is the interaction shell
- Research is a capability path
- Document workflow is the controlled execution path for file-producing work
- Office/PDF writes should not happen through unconstrained tool-calling alone

Recommended runtime flow:

`created -> analyzing -> planned -> awaiting_confirm -> executing -> verifying -> done/failed`

### Canonical User-to-Artifact Flow

The following is the only permitted lifecycle for a user request. It is the
source of truth for routing, persistence, SSE events, and the task panel.

```mermaid
flowchart TD
    A[用户输入] --> B{Intent Router}
    B -->|聊天 / 只读| C[ConversationAgent]
    C --> D[回复或只读工具结果]
    C -->|提出文件副作用| E
    B -->|文档生成 / 修改| E[创建并持久化唯一 Task]
    E --> F[analyzing: 解析需求、读取输入、可选检索]
    F --> G{信息是否充分?}
    G -->|否| H[awaiting_confirm: ambiguity_resolution]
    H -->|用户补充| F
    H -->|用户拒绝| R[rejected]
    G -->|是| I[planned: 生成结构化计划]
    I --> J[awaiting_confirm: plan_review]
    J -->|用户确认且计划版本匹配| K[executing: OfficeCLI / 确定性工具]
    J -->|用户拒绝| R
    J -->|用户补充 / 修改| F
    K -->|执行失败| L[failed]
    K -->|执行成功| M[verifying: Verifier 重新读取并校验]
    M -->|通过| N[done: 持久化产物与校验结果]
    M -->|不通过| L
    N --> O[同一 task_id 的 SSE、右侧栏与聊天交付]
```

Flow invariants:

- Router only chooses `chat` or `document`; it never creates a temporary task
  panel that is unrelated to a persisted Task.
- A document-looking request with insufficient information still creates one
  Task, but its first blocking state is `ambiguity_resolution`, not execution.
- `TaskStatus.DONE` is reachable only after a successful deterministic
  execution result and a passing `Verifier` result. Tool success alone is not
  completion.
- A confirmation, rejection, revision, retry, or SSE event always carries the
  same persisted `task_id` and the relevant plan/version identifier. The system
  must never select "the latest pending task" as a substitute.
- Chat may use read-only tools freely. A proposed file write upgrades the turn
  into the same document Task lifecycle before the tool is invoked.
- `OfficeTaskRunner` is an execution adapter only; it cannot own confirmation,
  terminal status, or a parallel `DocumentJob` lifecycle.
- Every verifier adapter normalizes its result to
  `{passed, checks, error?}`. Format-specific fields such as `issues` are
  converted before reaching the Orchestrator.
- Task state, plan, confirmation record, action results, output paths and
  verification result must survive process restart. In-memory maps may cache
  them, but cannot be the source of truth.

### Research-backed PPT quality gates

PPT research is a bounded transformation, not a direct copy of search snippets:

`web_search -> canonical URL/content de-duplication -> evidence records -> SlideSpec ->`
`OfficeCLI render -> structural/layout/text verification`

- Retrieval filtering removes duplicate canonical URLs and exact duplicate content before sources
  reach the evidence pool. The evidence pool also rejects near-identical snippets so a fallback
  cannot manufacture page count by rotating one fact across multiple slides.
- The pre-confirmation PPT plan rejects slides whose rendered body and key message are duplicates.
  When independent evidence cannot support the requested page count, the flow asks for more
  sources rather than creating a repetitive deck.
- The renderer applies per-layout text budgets. Source footers use compact source IDs; the full
  source record remains in task data. This prevents long titles and citations from overflowing
  fixed text boxes.
- The post-render verifier is authoritative: it validates OpenXML, checks OfficeCLI layout
  findings, and inspects the PPT `text` view page by page. PPT `outline` is not a body-content
  model and must not be used to infer that a page is empty.
- A layout finding remains blocking, but the user-facing error must include its slide number and
  OfficeCLI reason (for example, text overflow), not a generic failure only.

`awaiting_confirm` subtypes:

- `plan_review` — 首次执行前审阅 plan，确认后 → `executing`
- `risky_action` — 执行中遇到高风险写操作（删除、覆盖等），暂停后 → 继续当前 step 或 abort
- `ambiguity_resolution` — 分析或规划阶段发现歧义，需用户补充决定，响应后 → 回退到 `analyzing` 或 `planned` 重新处理

Current alignment:

- `packages/agent_core/orchestrator.py`
- `packages/agent_core/state_machine.py`

Chat integration rule:

- `ConversationAgent` owns session text, SSE translation, and read-only conversational turns.
- When a chat turn has already prepared a document write, it registers one planned action with
  `Orchestrator`; the orchestrator owns the confirmation, state transition, audit trail,
  execution outcome, and verification decision.
- `OfficeTaskRunner` is the Office execution adapter for that action. It may emit Office-specific
  progress and invoke deterministic tools, but it must not create a competing document lifecycle.

### Content Context Role

Document follow-ups first resolve a persistent `active_content_id`, rather than
extracting a new topic from every sentence. This is a narrow, controlled role
inside the same document workflow — it is not an autonomous second agent.

- The runtime supplies only same-session content candidates and validates the selected ID.
- `ContentContextResolver` may use the configured LLM for ambiguous references. Explicit requests
  to create a new document or change topic may unbind; an uncertain result asks the user instead.
- A request such as “少一半表格，整理成 Word” binds the current draft, plans a revision and export,
  then enters the normal `awaiting_confirm` gate.
- The revision is stored in the planned action, not written into the source draft. A verified output
  becomes the new active content only after `Verifier` passes.

### 4.3 Analyzer / Router

Responsibilities:

- Detect file type and document subtype
- Classify task intent
- Extract enough context to plan safely
- Mark risky or ambiguous cases early

Typical outputs:

- input summary
- document structure
- field candidates
- OCR requirement
- task class
- risk level

This should remain mostly read-only.

Current document routing uses a hybrid intent module: deterministic rules lock
the requested output format, write policy, and obvious task category; an LLM
may refine a constrained `DocumentIntent` only after receiving a capability
catalog. Runtime validation merges the result and rejects unsupported
capabilities rather than letting the model promise them.

After intent resolution, `SemanticDocumentPlanner` is the single seam for
LLM-first research planning. It accepts only topic, output format, and the
validated intent, then returns bounded retrieval queries and section evidence
requirements—not prose or factual claims. Retrieval, source cleaning, and the
format-specific quality gates remain deterministic and must pass before the
confirmation gate exposes a file write.

### 4.4 Planner

Responsibilities:

- Convert user intent plus analysis into a structured plan
- Select capabilities, not raw shell commands
- Emit uncertainties explicitly
- Mark actions that require confirmation

The planner should output a stable schema, for example:

- `intent`
- `input_artifacts`
- `actions`
- `uncertainties`
- `requires_confirmation`
- `expected_outputs`
- `verification_checks`

Important boundary:

- The planner proposes
- The runtime decides
- The tool executes

### 4.5 Confirmation Gate

Responsibilities:

- Enforce write policies
- Stop on ambiguous operations
- Surface a human-readable plan summary
- Record approval or rejection decisions

This should be a first-class module, not a boolean hidden inside planner output.

### 4.6 Executor

Responsibilities:

- Resolve capabilities from the registry
- Execute deterministic tool calls
- Normalize outputs and errors
- Persist generated artifacts
- Emit per-action audit events

The executor should never let the model improvise arbitrary writes at runtime.

### 4.7 Verifier

Responsibilities:

- Re-read output artifacts
- Validate structural correctness
- Check whether expected content exists
- Detect partial failures and malformed outputs
- For research-backed deliverables, reject irrelevant sources, scraped-page noise,
  unlabelled metrics, and content that does not satisfy the requested document type
  before any file is written

Examples:

- Can the generated docx open successfully
- Was the expected worksheet updated
- Did exported PDF text contain required fields

### 4.8 Capability Registry

Responsibilities:

- Expose the system's usable capabilities
- Store capability metadata, schema, risk class, and adapter binding
- Hide whether an ability is native or MCP-backed

The planner and executor should work with `CapabilitySpec`, not implementation details.

Suggested capability fields:

- `name`
- `kind` (`native` or `mcp`)
- `description`
- `input_schema`
- `output_schema`
- `risk_level`
- `requires_confirmation`
- `adapter`
- `tags`

This is an evolution of the current `ToolRegistry`.

### 4.9 Native Adapters

Responsibilities:

- Wrap local deterministic tools
- Normalize parameter validation
- Provide stable outputs to the executor

First native adapters:

- `officecli` for `docx/xlsx/pptx`
- local PDF parsing
- OCR pipeline
- file storage
- task storage
- audit storage

### 4.10 MCP Client Adapters

Responsibilities:

- Connect to external MCP servers
- Discover and map external tools into internal `CapabilitySpec`
- Apply local policy before use
- Normalize errors and result payloads

Good MCP targets later:

- `email`
- `web search`
- `database query`
- `knowledge base`
- `calendar`

MCP is an extension surface, not the state machine core.

## 5. Native Tools vs MCP Tools

Conceptually:

- Native tools are your agent's in-process or directly managed abilities
- MCP tools are external abilities connected through an MCP client

Inside the runtime, both should look the same:

```text
Planner -> Capability Registry -> Executor
```

The planner should request capabilities such as:

- `fill_excel_template`
- `extract_pdf_text`
- `send_email_with_attachment`

It should not care whether the capability comes from:

- local `officecli`
- local PDF/OCR code
- an external MCP server

That distinction belongs in the adapter layer.

## 6. Data and Audit Model

The system needs two persistent stores.

### 6.1 Task and Artifact Store

Stores:

- task metadata
- task state
- input file paths
- output artifact paths
- plan snapshots
- confirmation records

Suggested storage:

- `SQLite` for metadata
- local filesystem for artifacts

### 6.2 Audit/Event Store

Stores:

- state transitions
- planner decisions
- confirmation requests
- tool execution events
- verification results
- failure reasons

Suggested event shape:

- `event_id`
- `task_id`
- `event_type`
- `timestamp`
- `actor`
- `step`
- `payload`

Audit must be append-only in normal operation.

## 7. Recommended Runtime Contract

Each task should move through this contract:

1. Accept input and create a task
2. Analyze artifacts and classify intent
3. Generate a structured plan
4. Pause if any action requires confirmation
5. Execute approved actions via capabilities
6. Verify outputs
7. Persist artifacts, status, and audit events

Recommended failure policy:

- fail fast on invalid plan or missing capability
- pause instead of guessing when intent is ambiguous
- keep partial artifacts traceable
- never hide tool errors behind generic summaries

## 8. Recommended Repo Shape

Target structure based on the current repository:

```text
apps/
  api/
  web/

packages/
  agent_core/
    orchestrator.py
    state_machine.py
    analyzer.py
    router.py
    planner.py
    confirmation_gate.py
    executor.py
    verifier.py
    capability_registry.py
    policy.py
  tooling/
    officecli/
    pdf/
    ocr/
    storage/
    mcp_client/
  schemas/
    task.py
    plan.py
    events.py
    capability.py
    artifact.py

storage/
  artifacts/
  sessions/
  audit/
  db/

tests/
  test_agent_core/
  test_tooling/
  fixtures/
```

Notes:

- `capability_registry.py` should gradually replace the current `packages/tooling/registry.py`
- `packages/tooling/mcp_client/` should contain MCP connection, discovery, mapping, and execution adapters
- `packages/schemas/capability.py` should define the unified capability contract

## 9. Phased Delivery Plan

### Phase 1: Stabilize the Core

Goal:

- make the current state-machine runtime explicit and persistent

Work:

- separate orchestrator responsibilities more clearly
- persist tasks, plans, confirmations, and audit events
- normalize executor and verifier result schemas

### Phase 2: Lock the Capability Contract

Goal:

- stop exposing raw tools directly to planning logic

Work:

- introduce `CapabilitySpec`
- upgrade `ToolRegistry` into a capability registry
- mark risk level and confirmation policy per capability

### Phase 3: Solidify Office Assistant Features

Goal:

- make Word/Excel/PDF the first reliable vertical

Work:

- keep `officecli` as the native adapter for `docx/xlsx/pptx`
- build PDF text extraction, classification, and OCR fallback
- build verification rules per document type

### Phase 4: Add MCP Extension Layer

Goal:

- allow controlled external capability expansion

Work:

- add MCP client connection management
- map external tools to internal capability specs
- add allowlist and risk policy before exposing external capabilities

### Phase 5: Add Better Human-in-the-Loop UX

Goal:

- make confirmation and audit usable in the Web UI

Work:

- show plan preview and uncertainty list
- show approval checkpoints
- show full audit timeline

## 10. What MCP Is Good For Here

MCP is a good fit for:

- connecting external capability providers without hard-coding each integration
- reusing existing tool ecosystems
- exposing DocFlow Agent itself as a higher-level MCP server later

MCP is not the right place for:

- core state transitions
- confirmation policy ownership
- audit truth source
- local document execution control

Practical rule:

- local document operations stay native first
- external systems enter through MCP adapters

## 11. Final Recommendation

The correct base for this project is:

`state machine runtime + capability registry + native document adapters + MCP extension adapters + persistent audit`

Not:

- a free-form ReAct loop
- a chat shell as the main runtime
- a tool system that exposes raw external tools directly to the planner

If implemented this way, the project stays stable for office-document workflows now and remains extensible for email, web, database, and future skills later.
