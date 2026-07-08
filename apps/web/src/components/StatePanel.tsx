"use client";

import { useEffect, useMemo, useState } from "react";
import {
  CheckCircle2,
  Circle,
  ChevronLeft,
  ChevronRight,
  FileText,
  Loader2,
  AlertTriangle,
  XCircle,
} from "lucide-react";
import { getSession, type OutputFileRef, type SessionDetail, type TaskEvent, type TaskInputSource, type TaskStepState } from "@/lib/chatApi";

interface StatePanelProps {
  sessionId: string | null;
  refreshKey?: number;
  liveTaskEvent?: TaskEvent | null;
}

function isClarificationTask(taskEvent: TaskEvent | null | undefined): boolean {
  if (!taskEvent) return false;
  if (taskEvent.confirmation_request?.kind === "ambiguity_resolution") return true;
  if (taskEvent.task_id?.includes("_clarify")) return true;
  if (taskEvent.task_type?.includes("需求确认")) return true;
  return false;
}

function shouldShowInStatePanel(taskEvent: TaskEvent | null | undefined): taskEvent is TaskEvent {
  if (!taskEvent?.task_id) return false;
  if (taskEvent.runtime_mode && taskEvent.runtime_mode !== "document") return false;
  if (isClarificationTask(taskEvent)) return false;

  const confirmationKind = taskEvent.confirmation_request?.kind;
  if (
    (taskEvent.status === "planned" || taskEvent.status === "awaiting_confirm") &&
    confirmationKind === "plan_review"
  ) {
    return false;
  }

  return true;
}

const TASK_STATUS_LABELS: Record<string, string> = {
  created: "已创建",
  analyzing: "分析中",
  planned: "已规划",
  awaiting_confirm: "待确认",
  executing: "执行中",
  verifying: "校验中",
  done: "已完成",
  failed: "失败",
  rejected: "已停止",
};

const TASK_STEPS: Record<string, TaskStepState[]> = {
  created: [{ label: "任务创建", status: "done" }],
  analyzing: [
    { label: "任务创建", status: "done" },
    { label: "分析文档", status: "active" },
  ],
  planned: [
    { label: "任务创建", status: "done" },
    { label: "分析文档", status: "done" },
    { label: "生成计划", status: "done" },
  ],
  awaiting_confirm: [
    { label: "任务创建", status: "done" },
    { label: "分析文档", status: "done" },
    { label: "生成计划", status: "done" },
    { label: "等待确认", status: "active" },
  ],
  executing: [
    { label: "任务创建", status: "done" },
    { label: "分析文档", status: "done" },
    { label: "生成计划", status: "done" },
    { label: "确认执行", status: "done" },
    { label: "执行操作", status: "active" },
  ],
  verifying: [
    { label: "任务创建", status: "done" },
    { label: "分析文档", status: "done" },
    { label: "生成计划", status: "done" },
    { label: "确认执行", status: "done" },
    { label: "执行操作", status: "done" },
    { label: "验证结果", status: "active" },
  ],
  done: [
    { label: "任务创建", status: "done" },
    { label: "分析文档", status: "done" },
    { label: "生成计划", status: "done" },
    { label: "确认执行", status: "done" },
    { label: "执行操作", status: "done" },
    { label: "验证结果", status: "done" },
  ],
  failed: [
    { label: "任务创建", status: "done" },
    { label: "处理失败", status: "failed" },
  ],
  rejected: [
    { label: "任务创建", status: "done" },
    { label: "任务已停止", status: "failed" },
  ],
};

function getActiveStepLabel(steps: TaskStepState[]): string | null {
  const activeStep = steps.find((step) => step.status === "active");
  if (activeStep) return activeStep.label;
  const failedStep = steps.find((step) => step.status === "failed");
  return failedStep?.label || null;
}

function getPathLabel(task: TaskEvent): string {
  switch (task.execution_path) {
    case "research_then_document":
      return "研究后生成";
    case "document_from_context":
      return "基于现有材料生成";
    case "research_only":
      return "仅研究";
    case "chat_only":
      return "纯聊天";
    default:
      return task.runtime_mode === "document" ? "文档任务" : "任务";
  }
}

function getStatusTone(taskStatus: string | null): string {
  switch (taskStatus) {
    case "done":
      return "bg-emerald-50 text-emerald-600";
    case "failed":
    case "rejected":
      return "bg-red-50 text-red-600";
    case "awaiting_confirm":
      return "bg-amber-50 text-amber-600";
    default:
      return "bg-indigo-50 text-indigo-600";
  }
}

function getStatusLabel(taskStatus: string | null): string {
  if (!taskStatus) return "未知";
  return TASK_STATUS_LABELS[taskStatus] || taskStatus;
}

function getTaskDisplayTitle(task: TaskEvent): string {
  const outputTitle = task.output_target?.title?.trim();
  if (outputTitle) return outputTitle;

  const fileTitle = task.result?.output_files?.[0]?.title?.trim();
  if (fileTitle) return fileTitle;

  const topic = task.confirmation_request?.details?.topic;
  if (typeof topic === "string" && topic.trim()) return topic.trim();

  const goalDetail = task.input_sources?.find((source) => source.kind === "goal")?.detail;
  const match = typeof goalDetail === "string" ? goalDetail.match(/《(.+?)》/) : null;
  if (match?.[1]) return match[1];

  return task.task_type || "文档任务";
}

function getTaskCategoryLabel(task: TaskEvent): string {
  if (task.task_type?.trim()) return task.task_type.trim();

  switch (task.artifact_kind) {
    case "pptx":
      return "PPT";
    case "docx":
      return "Word 报告";
    case "pdf":
      return "PDF";
    default:
      return "文档任务";
  }
}

function getTaskHistoryMeta(task: TaskEvent): string {
  return [getTaskCategoryLabel(task), getPathLabel(task)].filter(Boolean).join(" · ");
}

function renderOutputFile(file: OutputFileRef, index: number) {
  return (
    <div
      key={`${file.file_path}-${index}`}
      className="rounded-lg border border-gray-100 bg-white px-3 py-2"
    >
      <div className="flex items-center gap-2">
        <FileText size={13} className="text-indigo-500" />
        <span className="min-w-0 flex-1 truncate text-[11px] font-medium text-gray-800">
          {file.title}
        </span>
        <span className="rounded-full bg-gray-50 px-1.5 py-0.5 text-[9px] text-gray-500 ring-1 ring-gray-200">
          {file.output_format.toUpperCase()}
        </span>
      </div>
      <p className="mt-1 break-all font-mono text-[10px] leading-relaxed text-gray-500">
        {file.file_path}
      </p>
    </div>
  );
}

function renderInputSource(source: TaskInputSource, index: number) {
  return (
    <div key={`${source.kind}-${index}`} className="rounded-lg border border-gray-100 bg-white px-3 py-2">
      <p className="text-[10px] font-medium uppercase tracking-wide text-gray-400">{source.label}</p>
      <p className="mt-1 text-[11px] leading-relaxed text-gray-600">{source.detail}</p>
    </div>
  );
}

export default function StatePanel({
  sessionId,
  refreshKey = 0,
  liveTaskEvent = null,
}: StatePanelProps) {
  const [session, setSession] = useState<SessionDetail | null>(null);
  const [collapsed, setCollapsed] = useState(false);
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null);

  useEffect(() => {
    if (!sessionId) {
      setSession(null);
      return;
    }
    getSession(sessionId).then(setSession).catch(() => setSession(null));
  }, [sessionId, refreshKey]);

  const taskHistory = useMemo(() => {
    const tasks = session?.tasks ?? [];
    if (!shouldShowInStatePanel(liveTaskEvent)) return tasks;

    const filtered = tasks.filter((task) => task.task_id !== liveTaskEvent.task_id);
    return [liveTaskEvent, ...filtered];
  }, [liveTaskEvent, session]);

  useEffect(() => {
    if (taskHistory.length === 0) {
      setSelectedTaskId(null);
      return;
    }

    const preferredTaskId = liveTaskEvent?.task_id || taskHistory[0].task_id;
    if (!selectedTaskId || !taskHistory.some((task) => task.task_id === selectedTaskId)) {
      setSelectedTaskId(preferredTaskId);
    }
  }, [liveTaskEvent, selectedTaskId, taskHistory]);

  const currentTask = taskHistory.find((task) => task.task_id === selectedTaskId) || taskHistory[0] || null;
  const taskStatus = currentTask?.status || null;
  const steps = currentTask?.steps && currentTask.steps.length > 0
    ? currentTask.steps
    : taskStatus ? TASK_STEPS[taskStatus] || [] : [];
  const activeStepLabel = getActiveStepLabel(steps);
  const hasRunningTask = taskStatus && !["done", "failed", "rejected"].includes(taskStatus);

  useEffect(() => {
    if (hasRunningTask) {
      setCollapsed(false);
    }
  }, [hasRunningTask]);

  if (collapsed) {
    return (
      <div className="flex w-10 flex-shrink-0 flex-col items-center border-l border-gray-100 bg-[#fafafa] py-4">
        <button
          onClick={() => setCollapsed(false)}
          className="flex h-7 w-7 items-center justify-center rounded-lg text-gray-400 transition hover:bg-gray-100 hover:text-gray-600"
          title="展开文档任务面板"
        >
          <ChevronLeft size={14} strokeWidth={2} />
        </button>
        {hasRunningTask && (
          <div className="mt-3">
            <Loader2 size={14} className="animate-spin text-indigo-500" />
          </div>
        )}
      </div>
    );
  }

  return (
    <aside className="flex w-72 flex-shrink-0 flex-col border-l border-gray-100 bg-[#fafafa] animate-slide-in-right">
      <div className="flex items-center justify-between border-b border-gray-100 px-4 py-3">
        <div>
          <span className="text-[11px] font-medium uppercase tracking-widest text-gray-400">
            文档任务
          </span>
          <p className="mt-1 text-[10px] text-gray-400">
            {taskHistory.length > 0 ? `${taskHistory.length} 条任务记录` : "当前会话暂无文档任务"}
          </p>
        </div>
        <button
          onClick={() => setCollapsed(true)}
          className="flex h-6 w-6 items-center justify-center rounded-md text-gray-400 transition hover:bg-gray-100 hover:text-gray-600"
          title="收起文档任务面板"
        >
          <ChevronRight size={13} strokeWidth={2} />
        </button>
      </div>

      <div className="flex-1 overflow-y-auto px-4 py-4">
        {!session && taskHistory.length === 0 ? (
          <div className="flex flex-col items-center justify-center py-12 text-center">
            <Circle size={20} className="text-gray-300" />
            <p className="mt-3 text-[11px] text-gray-400">选择会话查看文档任务</p>
          </div>
          ) : taskHistory.length === 0 ? (
          <div className="flex flex-col items-center justify-center py-12 text-center">
            <Circle size={20} className="text-gray-300" />
            <p className="mt-3 text-[11px] text-gray-400">当前会话还没有文档任务</p>
            <p className="mt-1 text-[10px] text-gray-300">计划审阅中的候选任务不会默认出现在这里</p>
          </div>
        ) : (
          <div className="space-y-4">
            {taskHistory.length > 1 && (
              <section>
                <p className="mb-2 text-[10px] font-medium uppercase tracking-wide text-gray-400">
                  历史任务
                </p>
                <div className="space-y-2">
                  {taskHistory.map((task) => (
                    <button
                      key={task.task_id}
                      onClick={() => setSelectedTaskId(task.task_id)}
                      className={`w-full rounded-xl border px-3 py-2 text-left transition ${
                        currentTask?.task_id === task.task_id
                          ? "border-indigo-200 bg-indigo-50/70"
                          : "border-gray-100 bg-white hover:border-gray-200"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate text-[12px] font-medium text-gray-800">
                          {getTaskDisplayTitle(task)}
                        </span>
                        <span className={`rounded-full px-1.5 py-0.5 text-[9px] ${getStatusTone(task.status)}`}>
                          {getStatusLabel(task.status)}
                        </span>
                      </div>
                      <p className="mt-1 text-[10px] text-gray-500">{getTaskHistoryMeta(task)}</p>
                    </button>
                  ))}
                </div>
              </section>
            )}

            {currentTask && (
              <>
                <section>
                  <p className="mb-2 text-[10px] font-medium uppercase tracking-wide text-gray-400">
                    任务详情
                  </p>
                </section>
                <section className="rounded-xl border border-gray-100 bg-white p-3 shadow-sm">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <p className="text-[13px] font-medium text-gray-900">
                        {getTaskDisplayTitle(currentTask)}
                      </p>
                      <p className="mt-1 text-[10px] text-gray-500">
                        {getTaskHistoryMeta(currentTask)}
                      </p>
                    </div>
                    <span className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${getStatusTone(taskStatus)}`}>
                      {getStatusLabel(taskStatus)}
                    </span>
                  </div>
                  {currentTask.message && (
                    <p className="mt-2 text-[11px] leading-relaxed text-gray-600">
                      {currentTask.message}
                    </p>
                  )}
                  {activeStepLabel && hasRunningTask && (
                    <p className="mt-2 text-[10px] font-medium text-indigo-500">
                      当前步骤：{activeStepLabel}
                    </p>
                  )}
                </section>

                {currentTask.input_sources && currentTask.input_sources.length > 0 && (
                  <section>
                    <p className="mb-2 text-[10px] font-medium uppercase tracking-wide text-gray-400">
                      输入来源
                    </p>
                    <div className="space-y-2">
                      {currentTask.input_sources.map(renderInputSource)}
                    </div>
                  </section>
                )}

                <section>
                  <p className="mb-2 text-[10px] font-medium uppercase tracking-wide text-gray-400">
                    输出产物
                  </p>
                  <div className="space-y-2">
                    {currentTask.result?.output_files?.length ? (
                      currentTask.result.output_files.map(renderOutputFile)
                    ) : currentTask.output_target?.file_path ? (
                      <div className="rounded-lg border border-gray-100 bg-white px-3 py-2">
                        <div className="flex items-center gap-2">
                          <FileText size={13} className="text-indigo-500" />
                          <span className="text-[11px] font-medium text-gray-800">
                            {currentTask.output_target.title || "目标文件"}
                          </span>
                          {currentTask.output_target.output_format && (
                            <span className="rounded-full bg-gray-50 px-1.5 py-0.5 text-[9px] text-gray-500 ring-1 ring-gray-200">
                              {currentTask.output_target.output_format.toUpperCase()}
                            </span>
                          )}
                        </div>
                        <p className="mt-1 break-all font-mono text-[10px] leading-relaxed text-gray-500">
                          {currentTask.output_target.file_path}
                        </p>
                      </div>
                    ) : (
                      <div className="rounded-lg border border-dashed border-gray-200 px-3 py-3 text-[11px] text-gray-400">
                        结果文件将在执行完成后显示
                      </div>
                    )}
                  </div>
                </section>

                <section>
                  <p className="mb-2 text-[10px] font-medium uppercase tracking-wide text-gray-400">
                    执行进度
                  </p>
                  <div className="space-y-1 rounded-xl border border-gray-100 bg-white p-3 shadow-sm">
                    {steps.map((step, index) => (
                      <div key={index} className="flex items-start gap-3 py-1.5">
                        <div className="flex flex-col items-center">
                          {step.status === "done" ? (
                            <CheckCircle2 size={16} className="text-emerald-500" />
                          ) : step.status === "active" ? (
                            <div className="relative">
                              <div className="h-4 w-4 rounded-full border-2 border-indigo-400 animate-breathe" />
                              <div className="absolute inset-1 rounded-full bg-indigo-500" />
                            </div>
                          ) : step.status === "failed" ? (
                            <XCircle size={16} className="text-red-500" />
                          ) : (
                            <Circle size={16} className="text-gray-300" />
                          )}
                          {index < steps.length - 1 && (
                            <div className={`mt-1 h-5 w-px ${step.status === "done" ? "bg-emerald-200" : "bg-gray-200"}`} />
                          )}
                        </div>
                        <div className="min-w-0 flex-1 pt-0.5">
                          <span className={`text-[12px] ${
                            step.status === "done" ? "text-gray-500" :
                            step.status === "active" ? "font-medium text-gray-900" :
                            step.status === "failed" ? "text-red-600" :
                            "text-gray-400"
                          }`}>
                            {step.label}
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                </section>

                {currentTask.result?.verification?.checks?.length ? (
                  <section>
                    <p className="mb-2 text-[10px] font-medium uppercase tracking-wide text-gray-400">
                      校验结果
                    </p>
                    <div className="space-y-2">
                      {currentTask.result.verification.checks.map((check, index) => (
                        <div key={`${check.name}-${index}`} className="rounded-lg border border-gray-100 bg-white px-3 py-2">
                          <div className="flex items-center gap-2">
                            <span className={`rounded-full px-1.5 py-0.5 text-[9px] ${
                              check.passed ? "bg-emerald-50 text-emerald-600" : "bg-red-50 text-red-600"
                            }`}>
                              {check.passed ? "通过" : "未通过"}
                            </span>
                            <span className="text-[11px] font-medium text-gray-700">{check.name}</span>
                          </div>
                          <p className="mt-1 text-[10px] leading-relaxed text-gray-500">{check.detail}</p>
                        </div>
                      ))}
                    </div>
                  </section>
                ) : null}

                {currentTask.error && (
                  <section className="rounded-lg border border-red-100 bg-red-50 px-3 py-2">
                    <div className="flex items-start gap-2">
                      <AlertTriangle size={12} className="mt-0.5 flex-shrink-0 text-red-500" />
                      <p className="text-[11px] leading-relaxed text-red-600">{currentTask.error}</p>
                    </div>
                  </section>
                )}
              </>
            )}
          </div>
        )}
      </div>
    </aside>
  );
}
