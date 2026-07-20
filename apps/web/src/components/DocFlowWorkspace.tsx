"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import {
  BookOpen,
  FileDown,
  FileText,
  LayoutDashboard,
  LoaderCircle,
  MessageSquareText,
  Plus,
  Search,
  Send,
  Sparkles,
  Wrench,
} from "lucide-react";
import {
  confirmSessionTaskStream,
  createSession,
  downloadSessionContent,
  getSession,
  listSessions,
  sendMessageStream,
  type SessionDetail,
  type SessionSummary,
  type TaskEvent,
} from "@/lib/chatApi";

const STATUS_LABEL: Record<string, string> = {
  analyzing: "分析中",
  planned: "计划已准备",
  awaiting_confirm: "等待确认",
  executing: "正在执行",
  verifying: "正在校验",
  done: "已完成",
  failed: "执行失败",
  rejected: "已停止",
};

export default function DocFlowWorkspace() {
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [session, setSession] = useState<SessionDetail | null>(null);
  const [roundTask, setRoundTask] = useState<TaskEvent | null>(null);
  const [isSending, setIsSending] = useState(false);
  const [isResolvingTask, setIsResolvingTask] = useState(false);
  const [loading, setLoading] = useState(true);

  const refreshSessions = async (preferredId?: string) => {
    const next = await listSessions();
    setSessions(next);
    const selected = preferredId || activeId || next[0]?.id || null;
    if (selected) setActiveId(selected);
    return next;
  };

  const refreshSession = async (id: string, { restoreTask = true } = {}) => {
    const detail = await getSession(id);
    setSession(detail);
    if (restoreTask) setRoundTask(detail.tasks?.[0] || null);
  };

  useEffect(() => {
    refreshSessions()
      .catch(() => setSessions([]))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    if (!activeId) {
      setSession(null);
      setIsSending(false);
      setIsResolvingTask(false);
      return;
    }
    setRoundTask(null);
    setIsSending(false);
    setIsResolvingTask(false);
    refreshSession(activeId).catch(() => setSession(null));
  }, [activeId]);

  const createNewSession = async () => {
    const created = await createSession();
    await refreshSessions(created.id);
  };

  const handleSend = async (
    content: string,
    onStreamText: (text: string) => void,
    onToolEvent: (text: string) => void,
  ) => {
    if (!activeId) return;
    // 后端 router 是意图的唯一权威。本轮先隐藏历史任务，仅在收到 task_event 时点亮任务 UI。
    setRoundTask(null);
    let accumulated = "";
    for await (const event of sendMessageStream(activeId, content)) {
      if (event.type === "text") {
        accumulated += event.payload.content;
        onStreamText(accumulated);
      } else if (event.type === "tool_call") {
        const isSearching = event.payload.tools.includes("web_search");
        onToolEvent(isSearching ? "正在检索公开资料…" : `调用工具：${event.payload.tools.join("、") || "未知工具"}`);
      } else if (event.type === "tool_result") {
        onToolEvent(event.payload.name === "web_search" ? "检索完成，正在整理回复。" : `工具已返回：${event.payload.name || "未知工具"}`);
      } else if (event.type === "task_event") {
        setRoundTask(event.payload);
      } else if (event.type === "done") {
        // 当前轮是否显示任务只由本次流决定，不能在纯聊天完成时从历史任务重新点亮。
        await refreshSession(activeId, { restoreTask: false });
        await refreshSessions(activeId);
      } else if (event.type === "error") {
        throw new Error(event.payload.error_detail);
      }
    }
  };

  const handleAmbiguityResolution = async (
    taskId: string,
    confirmed: boolean,
    userInput: string,
    onStreamText: (text: string) => void,
    onToolEvent: (text: string) => void,
  ) => {
    if (!activeId) throw new Error("会话不存在，无法提交补充信息");
    setIsResolvingTask(true);
    let accumulated = "";
    try {
      for await (const event of confirmSessionTaskStream(activeId, taskId, confirmed, userInput)) {
        if (event.type === "text") {
          accumulated += event.payload.content;
          onStreamText(accumulated);
        } else if (event.type === "tool_call") {
          onToolEvent(`调用工具：${event.payload.tools.join("、") || "未知工具"}`);
        } else if (event.type === "tool_result") {
          onToolEvent(`工具已返回：${event.payload.name || "未知工具"}`);
        } else if (event.type === "task_event") {
          setRoundTask(event.payload);
        } else if (event.type === "done") {
          await refreshSession(activeId, { restoreTask: false });
          await refreshSessions(activeId);
        } else if (event.type === "error") {
          throw new Error(event.payload.error_detail);
        }
      }
    } finally {
      setIsResolvingTask(false);
    }
  };

  return (
    <main className="df-workspace-shell">
      <AppDock />
      <DocumentLibrary
        sessions={sessions}
        activeId={activeId}
        loading={loading}
        onSelect={setActiveId}
        onCreate={createNewSession}
      />
      <section className="df-main">
        <WorkspaceHeader session={session} task={roundTask} isConversationActive={isSending || isResolvingTask} />
        <div className="df-workspace-grid">
          <ConversationPanel
            session={session}
            task={roundTask}
            onSend={handleSend}
            onResolveAmbiguity={handleAmbiguityResolution}
            onSendingChange={setIsSending}
            isResolvingTask={isResolvingTask}
          />
          <aside className="df-preview-pane">
            <QualityPanel />
            <ArtifactPreview session={session} />
          </aside>
        </div>
      </section>
    </main>
  );
}

export function AppDock() {
  return (
    <aside className="df-dock" aria-label="主导航">
      <div className="df-brand" aria-label="DocFlow"><FileText size={20} /></div>
      <nav>
        <button className="is-active" aria-label="工作台"><LayoutDashboard size={19} /></button>
        <button aria-label="文档库"><BookOpen size={19} /></button>
        <button aria-label="对话"><MessageSquareText size={19} /></button>
      </nav>
      <span className="df-avatar">XW</span>
    </aside>
  );
}

export function DocumentLibrary({
  sessions,
  activeId,
  loading,
  onSelect,
  onCreate,
}: {
  sessions: SessionSummary[];
  activeId: string | null;
  loading: boolean;
  onSelect: (id: string) => void;
  onCreate: () => Promise<void>;
}) {
  const [query, setQuery] = useState("");
  const visible = sessions.filter((item) => item.title.toLowerCase().includes(query.toLowerCase()));
  return (
    <aside className="df-library">
      <div className="df-library-head"><span>我的工作区</span><span>···</span></div>
      <button className="df-new-task" onClick={() => void onCreate()}><span>新建文档任务</span><Plus size={16} /></button>
      <label className="df-search"><Search size={15} /><input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="搜索会话" /></label>
      <p className="df-section-label">最近文档</p>
      <div className="df-session-list">
        {loading ? <p className="df-muted">正在加载…</p> : null}
        {visible.map((item) => (
          <button
            key={item.id}
            onClick={() => onSelect(item.id)}
            className={`df-session-link ${item.id === activeId ? "is-active" : ""}`}
          >
            <small>{item.output_formats.length ? item.output_formats.join(" · ").toUpperCase() : "对话会话"}</small>
            <strong>{item.title || "未命名会话"}</strong>
          </button>
        ))}
        {!loading && visible.length === 0 ? <p className="df-muted">没有匹配的会话</p> : null}
      </div>
    </aside>
  );
}

export function WorkspaceHeader({
  session,
  task,
  isConversationActive,
}: {
  session: SessionDetail | null;
  task: TaskEvent | null;
  isConversationActive: boolean;
}) {
  return (
    <header className="df-header">
      <div className="df-crumb"><span>工作台 / {task ? "文档任务" : "对话"}</span><strong>{session?.title || "选择一个会话"}</strong></div>
      {task ? (
        <span className={`df-status df-status-${task.status}`}><i />{STATUS_LABEL[task.status] || task.status}</span>
      ) : (
        <span className="df-presence">{isConversationActive ? "对话中" : "准备就绪"}</span>
      )}
    </header>
  );
}

export function ConversationPanel({
  session,
  task,
  onSend,
  onResolveAmbiguity,
  onSendingChange,
  isResolvingTask,
}: {
  session: SessionDetail | null;
  task: TaskEvent | null;
  onSend: (
    content: string,
    onText: (text: string) => void,
    onToolEvent: (text: string) => void,
  ) => Promise<void>;
  onResolveAmbiguity: (
    taskId: string,
    confirmed: boolean,
    userInput: string,
    onText: (text: string) => void,
    onToolEvent: (text: string) => void,
  ) => Promise<void>;
  onSendingChange: (isSending: boolean) => void;
  isResolvingTask: boolean;
}) {
  const [draft, setDraft] = useState("");
  const [streaming, setStreaming] = useState("");
  const [toolEvents, setToolEvents] = useState<string[]>([]);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const composing = useRef(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const messages = useMemo(() => session?.messages.filter((message) => message.role !== "tool") || [], [session]);

  // 新消息、流式增量或工具提示变化时，自动滚动到会话底部，保证实时可见。
  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages, streaming, toolEvents, sending]);

  const submit = async () => {
    const content = draft.trim();
    if (!content || !session || sending || isResolvingTask) return;
    setDraft("");
    setStreaming("");
    setToolEvents([]);
    setError("");
    setSending(true);
    onSendingChange(true);
    try {
      await onSend(content, setStreaming, (event) => setToolEvents((items) => [...items, event]));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "消息发送失败");
    } finally {
      // 流结束后清空临时流式气泡与工具提示，交回给持久化消息渲染，避免同一条回复重复出现。
      setStreaming("");
      setToolEvents([]);
      setSending(false);
      onSendingChange(false);
    }
  };

  if (!session) {
    return <section className="df-conversation"><div className="df-empty"><Sparkles size={24} /><p>创建或选择一个会话，开始文档任务。</p></div></section>;
  }
  return (
    <section className="df-conversation">
      <div className="df-conversation-content" ref={scrollRef}>
        <div className="df-kicker">{task ? "DOCUMENT BRIEF" : "CONVERSATION"}</div>
        <h1>{session.title || (task ? "新的文档任务" : "开始对话")}</h1>
        <p className="df-intro">
          {task
            ? "通过对话整理资料、制定计划，并在确认后生成可交付的 Office 文档。"
            : "直接提问或讨论想法；需要制作 Office 文档时，系统会自动进入受控任务流。"}
        </p>
        <div className="df-message-list">
          {messages.map((message, index) => (
            <article key={`${message.role}-${index}`} className={`df-message df-message-${message.role}`}>
              <small>{message.role === "user" ? "你" : "DocFlow"}</small>
              <p>{message.content}</p>
            </article>
          ))}
          {streaming ? <article className="df-message df-message-assistant df-streaming"><small>DocFlow</small><p>{streaming}</p></article> : null}
          {toolEvents.map((event, index) => <div className="df-tool-line" key={`${event}-${index}`}><Wrench size={14} />{event}</div>)}
          {sending && !streaming ? <div className="df-tool-line"><LoaderCircle size={14} className="df-spin" />正在处理请求…</div> : null}
        </div>
        <TaskTrace task={task} />
        <PlanCard
          task={task}
          onResolveAmbiguity={onResolveAmbiguity}
          onText={setStreaming}
          onToolEvent={(event) => setToolEvents((items) => [...items, event])}
        />
        {error ? <p className="df-error">{error}</p> : null}
      </div>
      <Composer
        value={draft}
        onChange={setDraft}
        onSubmit={submit}
        onCompositionChange={(value) => { composing.current = value; }}
        isComposing={() => composing.current}
        disabled={sending || isResolvingTask}
      />
    </section>
  );
}

export function TaskTrace({ task }: { task: TaskEvent | null }) {
  const steps = task?.steps || [];
  if (!task) return null;
  return (
    <section className="df-trace">
      <div className="df-trace-head"><strong>任务轨迹</strong><span>{STATUS_LABEL[task.status] || task.status}</span></div>
      <ol>
        {steps.length ? steps.map((step, index) => <li key={`${step.label}-${index}`} className={`is-${step.status}`}><i /><span>{step.label}</span></li>) : <li className="is-active"><i /><span>任务已创建，正在等待后续状态。</span></li>}
      </ol>
    </section>
  );
}

export function PlanCard({
  task,
  onResolveAmbiguity,
  onText,
  onToolEvent,
}: {
  task: TaskEvent | null;
  onResolveAmbiguity: (
    taskId: string,
    confirmed: boolean,
    userInput: string,
    onText: (text: string) => void,
    onToolEvent: (text: string) => void,
  ) => Promise<void>;
  onText: (text: string) => void;
  onToolEvent: (text: string) => void;
}) {
  if (!task) return null;
  if (task.confirmation_request?.kind === "ambiguity_resolution") {
    return (
      <ClarificationCard
        key={task.confirmation_request.request_id}
        task={task}
        onResolve={onResolveAmbiguity}
        onText={onText}
        onToolEvent={onToolEvent}
      />
    );
  }
  const waitingForConfirmation = Boolean(task.confirmation_request);
  return (
    <section className="df-plan-card">
      <small>{waitingForConfirmation ? "计划已准备" : "文档任务已启动"}</small>
      <strong>{task.plan_display || "正在编排文档执行计划"}</strong>
      <p>
        {waitingForConfirmation
          ? "确认、澄清与执行交互将在后续里程碑接入；当前显示真实任务状态。"
          : "任务状态将随服务端事件持续更新。"}
      </p>
    </section>
  );
}

export function ClarificationCard({
  task,
  onResolve,
  onText,
  onToolEvent,
}: {
  task: TaskEvent;
  onResolve: (
    taskId: string,
    confirmed: boolean,
    userInput: string,
    onText: (text: string) => void,
    onToolEvent: (text: string) => void,
  ) => Promise<void>;
  onText: (text: string) => void;
  onToolEvent: (text: string) => void;
}) {
  const request = task.confirmation_request;
  const [input, setInput] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const ambiguities = Array.isArray(request?.details.ambiguities)
    ? request.details.ambiguities.filter((item): item is string => typeof item === "string")
    : [];

  useEffect(() => {
    setInput("");
    setSubmitting(false);
    setError("");
  }, [request?.request_id]);

  if (!request || request.kind !== "ambiguity_resolution") return null;
  if (submitting) {
    return <p className="df-clarification-pending"><LoaderCircle size={14} className="df-spin" />正在恢复任务…</p>;
  }

  const resolve = async (confirmed: boolean) => {
    if (confirmed && !input.trim()) {
      setError("请先补充必要信息，再继续任务。");
      return;
    }
    setSubmitting(true);
    setError("");
    try {
      await onResolve(task.task_id, confirmed, confirmed ? input.trim() : "", onText, onToolEvent);
    } catch (reason) {
      setSubmitting(false);
      setError(reason instanceof Error ? reason.message : "提交补充信息失败");
    }
  };

  return (
    <section className="df-clarification-card" aria-live="polite">
      <div><small>需要你的补充</small><strong>{request.message}</strong></div>
      {ambiguities.length ? <ul>{ambiguities.map((issue, index) => <li key={`${issue}-${index}`}>{issue}</li>)}</ul> : null}
      <textarea value={input} onChange={(event) => setInput(event.target.value)} placeholder="请补充以上信息" />
      <div className="df-clarification-actions">
        <button type="button" onClick={() => void resolve(true)} disabled={!input.trim()}>提供补充</button>
        <button type="button" className="is-secondary" onClick={() => void resolve(false)}>放弃任务</button>
      </div>
      {error ? <p className="df-error">{error}</p> : null}
    </section>
  );
}

export function QualityPanel() {
  return <section className="df-quality"><span><i />质量检查</span><p>校验明细将在 M4 接入。</p></section>;
}

export function ArtifactPreview({ session }: { session: SessionDetail | null }) {
  const files = (session?.contents || []).filter((item) => item.is_saved && item.file_path);
  return (
    <section className="df-artifact">
      <div className="df-artifact-eyebrow">ARTIFACT PREVIEW</div>
      {files.length ? files.map((file) => (
        <article key={file.id} className="df-file-card">
          <FileText size={30} />
          <div><small>{file.output_format?.toUpperCase() || "FILE"}</small><strong>{file.title}</strong></div>
          <button onClick={() => session && downloadSessionContent(session.id, file.id)} aria-label={`下载 ${file.title}`}><FileDown size={17} /></button>
        </article>
      )) : <div className="df-preview-placeholder"><Wrench size={24} /><p>生成后的文件会显示在这里，可直接下载。</p></div>}
    </section>
  );
}

export function Composer({ value, onChange, onSubmit, onCompositionChange, isComposing, disabled }: {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  onCompositionChange: (value: boolean) => void;
  isComposing: () => boolean;
  disabled: boolean;
}) {
  return <div className="df-composer"><textarea value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)} onCompositionStart={() => onCompositionChange(true)} onCompositionEnd={() => onCompositionChange(false)} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey && !isComposing() && !(event.nativeEvent as KeyboardEvent).isComposing) { event.preventDefault(); onSubmit(); } }} placeholder="补充要求，或直接开始新的文档任务…" /><button disabled={disabled || !value.trim()} onClick={onSubmit} aria-label="发送"><Send size={17} /></button></div>;
}
