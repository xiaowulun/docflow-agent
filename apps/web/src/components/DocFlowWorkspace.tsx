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
  const [liveTask, setLiveTask] = useState<TaskEvent | null>(null);
  const [loading, setLoading] = useState(true);

  const refreshSessions = async (preferredId?: string) => {
    const next = await listSessions();
    setSessions(next);
    const selected = preferredId || activeId || next[0]?.id || null;
    if (selected) setActiveId(selected);
    return next;
  };

  const refreshSession = async (id: string) => {
    const detail = await getSession(id);
    setSession(detail);
    const task = detail.tasks?.[0] || null;
    if (task) setLiveTask(task);
  };

  useEffect(() => {
    refreshSessions()
      .catch(() => setSessions([]))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    if (!activeId) {
      setSession(null);
      return;
    }
    setLiveTask(null);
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
    let accumulated = "";
    for await (const event of sendMessageStream(activeId, content)) {
      if (event.type === "text") {
        accumulated += event.payload.content;
        onStreamText(accumulated);
      } else if (event.type === "tool_call") {
        onToolEvent(`调用工具：${event.payload.tools.join("、") || "未知工具"}`);
      } else if (event.type === "tool_result") {
        onToolEvent(`工具已返回：${event.payload.name || "未知工具"}`);
      } else if (event.type === "task_event") {
        setLiveTask(event.payload);
      } else if (event.type === "done") {
        await refreshSession(activeId);
        await refreshSessions(activeId);
      } else if (event.type === "error") {
        throw new Error(event.payload.error_detail);
      }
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
        <WorkspaceHeader session={session} task={liveTask} />
        <div className="df-workspace-grid">
          <ConversationPanel session={session} task={liveTask} onSend={handleSend} />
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

export function WorkspaceHeader({ session, task }: { session: SessionDetail | null; task: TaskEvent | null }) {
  const label = task ? STATUS_LABEL[task.status] || task.status : "准备就绪";
  return (
    <header className="df-header">
      <div className="df-crumb"><span>工作台 / 文档任务</span><strong>{session?.title || "选择一个会话"}</strong></div>
      <span className={`df-status df-status-${task?.status || "idle"}`}><i />{label}</span>
    </header>
  );
}

export function ConversationPanel({
  session,
  task,
  onSend,
}: {
  session: SessionDetail | null;
  task: TaskEvent | null;
  onSend: (
    content: string,
    onText: (text: string) => void,
    onToolEvent: (text: string) => void,
  ) => Promise<void>;
}) {
  const [draft, setDraft] = useState("");
  const [streaming, setStreaming] = useState("");
  const [toolEvents, setToolEvents] = useState<string[]>([]);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const composing = useRef(false);
  const messages = useMemo(() => session?.messages.filter((message) => message.role !== "tool") || [], [session]);

  const submit = async () => {
    const content = draft.trim();
    if (!content || !session || sending) return;
    setDraft("");
    setStreaming("");
    setToolEvents([]);
    setError("");
    setSending(true);
    try {
      await onSend(content, setStreaming, (event) => setToolEvents((items) => [...items, event]));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "消息发送失败");
    } finally {
      setSending(false);
    }
  };

  if (!session) {
    return <section className="df-conversation"><div className="df-empty"><Sparkles size={24} /><p>创建或选择一个会话，开始文档任务。</p></div></section>;
  }
  return (
    <section className="df-conversation">
      <div className="df-conversation-content">
        <div className="df-kicker">DOCUMENT BRIEF</div>
        <h1>{session.title || "新的文档任务"}</h1>
        <p className="df-intro">通过对话整理资料、制定计划，并在确认后生成可交付的 Office 文档。</p>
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
        <PlanCard task={task} />
        {error ? <p className="df-error">{error}</p> : null}
      </div>
      <Composer
        value={draft}
        onChange={setDraft}
        onSubmit={submit}
        onCompositionChange={(value) => { composing.current = value; }}
        isComposing={() => composing.current}
        disabled={sending}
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

export function PlanCard({ task }: { task: TaskEvent | null }) {
  if (!task?.confirmation_request) return null;
  return <section className="df-plan-card"><small>计划已准备</small><strong>{task.plan_display || "已生成文档执行计划"}</strong><p>确认、澄清与执行交互将在后续里程碑接入；当前显示真实任务状态。</p></section>;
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
