/**
 * 对话 Agent API 封装
 *
 * 统一的 fetch 封装：非 JSON 响应时提取真实错误文本，
 * 不再甩出 "Unexpected token 'I'" 这类看不懂的解析报错。
 */

const API_BASE = "/api";

/**
 * 统一请求：解析 JSON，失败时把真实错误文本抛出
 */
async function request<T>(
  url: string,
  options?: RequestInit
): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url, options);
  } catch (e: any) {
    throw new Error(`网络请求失败：${e.message || "无法连接服务器"}`);
  }

  const text = await res.text();

  if (!res.ok) {
    let detail = text;
    try {
      const parsed = JSON.parse(text);
      detail = parsed.detail || parsed.message || JSON.stringify(parsed);
    } catch {
    }
    throw new Error(detail || `请求失败 (${res.status})`);
  }

  try {
    return JSON.parse(text) as T;
  } catch {
    throw new Error(`响应解析失败：${text.slice(0, 200)}`);
  }
}

export interface SessionSummary {
  id: string;
  title: string;
  output_formats: string[];
}

export interface ChatFileMeta {
  id: string;
  filename: string;
  file_type: string;
  extension: string;
  size_bytes: number;
}

export interface ResearchReference {
  title: string;
  url: string;
  note: string;
}

export interface ResearchArtifact {
  topic: string;
  user_goal: string;
  summary: string;
  key_points: string[];
  queries: string[];
  references: ResearchReference[];
  source_packets: Record<string, unknown>[];
}

export interface ConfirmationRequest {
  request_id: string;
  kind: "plan_review" | "risky_action" | "ambiguity_resolution";
  stage: "analyzing" | "planned" | "executing";
  message: string;
  blocking: boolean;
  options: string[];
  details: Record<string, unknown>;
  resume_from: string | null;
}

export interface VerificationCheck {
  name: string;
  passed: boolean;
  detail: string;
}

export interface ExecutionActionResult {
  action_id: string;
  tool_name: string;
  success: boolean;
  output: Record<string, unknown>;
  error: string | null;
}

export interface OutputFileRef {
  content_id?: string;
  title: string;
  file_path: string;
  output_format: string;
}

export interface TaskExecutionResult {
  success: boolean;
  error?: string;
  output_files?: OutputFileRef[];
  verification?: {
    passed: boolean;
    checks: VerificationCheck[];
  };
  execution_results?: ExecutionActionResult[];
}

export interface TaskStepState {
  label: string;
  status: "done" | "active" | "pending" | "failed";
  detail?: string;
}

export interface TaskInputSource {
  kind: string;
  label: string;
  detail: string;
}

export interface TaskOutputTarget {
  title?: string;
  file_path?: string;
  output_format?: string;
}

export interface TaskEvent {
  task_id: string;
  status: string;
  plan_version?: number;
  task_type?: string;
  runtime_mode?: string;
  execution_path?: string;
  artifact_kind?: string;
  input_sources?: TaskInputSource[] | null;
  output_target?: TaskOutputTarget | null;
  steps?: TaskStepState[] | null;
  plan_display?: string;
  confirmation_request?: ConfirmationRequest | null;
  result?: TaskExecutionResult | null;
  message?: string | null;
  error?: string | null;
  // 新增字段：实时进度
  stage_timings_ms?: Record<string, number>;
  current_step_detail?: string;
  progress_percent?: number;
  current_tool?: string | null;
  error_detail?: string | null;
  task_snapshot?: Record<string, unknown>;
}

export type TaskFeedbackCategory = "helpful" | "inaccurate" | "formatting" | "other";

export interface TaskFeedback {
  feedback_id: string;
  task_id: string;
  session_id: string;
  category: TaskFeedbackCategory;
  helpful: boolean | null;
  comment: string | null;
  created_at: string;
}

export interface ChatMessageMetadata {
  files?: ChatFileMeta[];
  task_event?: TaskEvent;
  output_files?: OutputFileRef[];
  research_artifact?: ResearchArtifact;
  document_task?: {
    tool_calls: { id: string; name: string; arguments: any }[];
    [key: string]: unknown;
  };
  response_ms?: number;
  stage_timings_ms?: Record<string, number>;
}

export interface ChatMessage {
  role: "user" | "assistant" | "tool";
  content: string;
  tool_name?: string;
  tool_calls?: { name: string; arguments: any }[];
  created_at?: string;
  metadata?: ChatMessageMetadata;
}

export interface SessionContent {
  id: string;
  title: string;
  content: string;
  content_type: string;
  output_format: string;
  is_saved: boolean;
  file_path?: string | null;
  createdAt: string;
  updatedAt: string;
}

export interface SessionDetail {
  id: string;
  title: string;
  status: string;
  model: string;
  messages: ChatMessage[];
  tasks?: TaskEvent[];
  contents: SessionContent[];
  createdAt: string;
  updatedAt: string;
}

/** 会话列表 */
export function listSessions(): Promise<SessionSummary[]> {
  return request<SessionSummary[]>(`${API_BASE}/chat/sessions`);
}

/** 新建会话 */
export function createSession(): Promise<SessionDetail> {
  return request<SessionDetail>(`${API_BASE}/chat/sessions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
  });
}

/** 获取单个会话详情 */
export function getSession(id: string): Promise<SessionDetail> {
  return request<SessionDetail>(`${API_BASE}/chat/sessions/${id}`);
}

export function downloadSessionContent(sessionId: string, contentId: string): void {
  window.open(
    `${API_BASE}/chat/sessions/${sessionId}/contents/${contentId}/download`,
    "_blank"
  );
}

export interface ArtifactPreviewManifest { page_count: number; pages: string[]; }
export function getSessionContentPreview(sessionId: string, contentId: string): Promise<ArtifactPreviewManifest> {
  return request<ArtifactPreviewManifest>(`${API_BASE}/chat/sessions/${sessionId}/contents/${contentId}/preview`);
}

/** 删除会话 */
export function deleteSession(id: string): Promise<void> {
  return request<void>(`${API_BASE}/chat/sessions/${id}`, {
    method: "DELETE",
  });
}

/** 重命名会话 */
export function renameSession(id: string, title: string): Promise<SessionDetail> {
  return request<SessionDetail>(`${API_BASE}/chat/sessions/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title }),
  });
}

/** 上传文件 */
export async function uploadFile(file: File): Promise<{
  id: string;
  filename: string;
  file_type: string;
  extension: string;
  file_path: string;
  size_bytes: number;
  extracted_text?: string;
}> {
  const formData = new FormData();
  formData.append("file", file);

  let res: Response;
  try {
    res = await fetch(`${API_BASE}/files/upload`, {
      method: "POST",
      body: formData,
    });
  } catch (e: any) {
    throw new Error(`网络请求失败：${e.message || "无法连接服务器"}`);
  }

  const text = await res.text();
  if (!res.ok) {
    let detail = text;
    try {
      const parsed = JSON.parse(text);
      const raw = parsed.detail || parsed.message || parsed;
      // 确保 detail 是字符串，避免 [object Object]
      detail = typeof raw === "string" ? raw : JSON.stringify(raw);
    } catch {}
    throw new Error(detail || `请求失败 (${res.status})`);
  }

  try {
    return JSON.parse(text);
  } catch {
    throw new Error(`响应解析失败：${text.slice(0, 200)}`);
  }
}

/** 后端 `packages/schemas/sse.py` 的两层 SSE envelope。 */
export type StreamEvent =
  | { type: "text"; event_id: string; sequence: number; payload: { content: string } }
  | { type: "tool_call"; event_id: string; sequence: number; payload: { tools: string[] } }
  | {
      type: "tool_result";
      event_id: string;
      sequence: number;
      payload: { name: string; result: unknown };
    }
  | { type: "task_event"; event_id: string; sequence: number; payload: TaskEvent }
  | { type: "done"; event_id: string; sequence: number; payload: Record<string, never> }
  | {
      type: "error";
      event_id: string;
      sequence: number;
      payload: { error: string; error_detail: string };
    };

type RawStreamEnvelope = {
  type: StreamEvent["type"];
  event_id: string;
  sequence: number;
  payload: Record<string, unknown>;
};

function decodeStreamEvent(data: string): StreamEvent {
  const envelope = JSON.parse(data) as RawStreamEnvelope;
  if (!envelope.event_id || !Number.isInteger(envelope.sequence) || envelope.sequence < 1) {
    throw new Error("SSE envelope 缺少有效 event_id 或 sequence");
  }
  const payload = envelope.payload || {};
  switch (envelope.type) {
    case "text":
      return { ...envelope, type: "text", payload: { content: String(payload.content || "") } };
    case "tool_call":
      return {
        ...envelope,
        type: "tool_call",
        payload: { tools: Array.isArray(payload.tools) ? (payload.tools as string[]) : [] },
      };
    case "tool_result":
      return {
        ...envelope,
        type: "tool_result",
        payload: { name: String(payload.name || ""), result: payload.result },
      };
    case "task_event":
      if (!payload.task_id || !payload.status) throw new Error("task_event payload 缺少任务状态");
      return { ...envelope, type: "task_event", payload: payload as unknown as TaskEvent };
    case "error":
      if (!payload.error || !payload.error_detail) throw new Error("error payload 缺少诊断信息");
      return {
        ...envelope,
        type: "error",
        payload: { error: String(payload.error), error_detail: String(payload.error_detail) },
      };
    case "done":
      return { ...envelope, type: "done", payload: {} };
    default:
      throw new Error(`未知 SSE 事件类型: ${envelope.type}`);
  }
}

async function* consumeSSE(response: Response): AsyncGenerator<StreamEvent> {
  const reader = response.body?.getReader();
  if (!reader) throw new Error("无法读取响应流");

  const decoder = new TextDecoder();
  let buffer = "";
  let lastSequence = 0;
  let receivedTerminalEvent = false;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const events = buffer.split("\n\n");
    buffer = events.pop() || "";
    for (const event of events) {
      for (const line of event.split("\n")) {
        if (!line.startsWith("data: ")) continue;
        try {
          const decoded = decodeStreamEvent(line.slice(6));
          if (decoded.sequence <= lastSequence) continue;
          if (lastSequence && decoded.sequence !== lastSequence + 1) {
            console.warn("SSE sequence 不连续，等待后续重连补发", { lastSequence, decoded });
          }
          lastSequence = decoded.sequence;
          if (decoded.type === "done" || decoded.type === "error") receivedTerminalEvent = true;
          yield decoded;
        } catch (error) {
          console.warn("SSE 解析失败", error);
        }
      }
    }
  }
  if (!receivedTerminalEvent) {
    throw new Error("SSE 流中断；后端未支持按 sequence 补发，将刷新会话快照恢复状态");
  }
}

/** 流式发送消息，返回异步迭代器 */
export async function* sendMessageStream(
  sessionId: string,
  content: string,
  fileIds: string[] = [],
  signal?: AbortSignal
): AsyncGenerator<StreamEvent> {
  const res = await fetch(`${API_BASE}/chat/sessions/${sessionId}/messages/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content, file_ids: fileIds }),
    signal,
  });

  if (!res.ok) {
    const text = await res.text();
    throw new Error(text || `请求失败 (${res.status})`);
  }

  yield* consumeSSE(res);
}

export function confirmSessionTask(
  sessionId: string,
  taskId: string,
  confirmed: boolean,
  userInput?: string
): Promise<{ message: ChatMessage; session: SessionDetail }> {
  return request<{ message: ChatMessage; session: SessionDetail }>(
    `${API_BASE}/chat/sessions/${sessionId}/tasks/${taskId}/confirm`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        confirmed,
        user_input: userInput,
      }),
    }
  );
}

/** 获取任务实时状态（轮询兜底） */
export async function getTaskStatus(
  sessionId: string,
  taskId: string
): Promise<TaskEvent | null> {
  try {
    return await request<TaskEvent>(
      `${API_BASE}/chat/sessions/${sessionId}/tasks/${taskId}/status`
    );
  } catch {
    return null;
  }
}

export function submitTaskFeedback(
  sessionId: string,
  taskId: string,
  category: TaskFeedbackCategory,
  comment?: string
): Promise<TaskFeedback> {
  return request<TaskFeedback>(
    `${API_BASE}/chat/sessions/${sessionId}/tasks/${taskId}/feedback`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        category,
        helpful: category === "helpful",
        comment: comment?.trim() || null,
      }),
    }
  );
}

/** SSE 流式确认执行任务 */
export async function* confirmSessionTaskStream(
  sessionId: string,
  taskId: string,
  confirmed: boolean,
  userInput?: string
): AsyncGenerator<StreamEvent> {
  const res = await fetch(
    `${API_BASE}/chat/sessions/${sessionId}/tasks/${taskId}/confirm/stream`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirmed, user_input: userInput }),
    }
  );

  if (!res.ok) {
    const text = await res.text();
    throw new Error(text || `请求失败 (${res.status})`);
  }

  yield* consumeSSE(res);
}
