"use client";

import { useEffect, useMemo, useState } from "react";
import {
  CheckCircle2,
  Circle,
  Clock3,
  Download,
  FileText,
  Loader2,
  XCircle,
} from "lucide-react";
import {
  downloadSessionContent,
  getSession,
  getTaskStatus,
  submitTaskFeedback,
  type OutputFileRef,
  type SessionDetail,
  type TaskFeedbackCategory,
  type TaskEvent,
  type TaskStepState,
} from "@/lib/chatApi";

interface StatePanelProps {
  sessionId: string | null;
  refreshKey?: number;
  liveTaskEvent?: TaskEvent | null;
}

function shouldShowInStatePanel(taskEvent: TaskEvent | null | undefined): taskEvent is TaskEvent {
  return Boolean(taskEvent?.task_id);
}

function getTaskDisplayTitle(task: TaskEvent): string {
  return (
    task.output_target?.title?.trim() ||
    task.result?.output_files?.[0]?.title?.trim() ||
    task.task_type?.trim() ||
    "文档任务"
  );
}

function getTaskFileType(task: TaskEvent): string {
  const outputFormat =
    task.output_target?.output_format ||
    task.result?.output_files?.[0]?.output_format ||
    task.artifact_kind ||
    "";
  return outputFormat ? outputFormat.toUpperCase() : "DOC";
}

function getFallbackSteps(status: string, artifactKind?: string): TaskStepState[] {
  const composeLabel = artifactKind === "pptx" ? "生成演示文稿" : "生成文档成品";
  const labels = ["确认主题与范围", "检索外部资料", "结构化整理", composeLabel, "落盘与结果校验"];
  if (status === "done") return labels.map((label) => ({ label, status: "done" }));
  if (status === "failed") {
    return labels.map((label, index) => ({
      label,
      status: index === labels.length - 1 ? "failed" : "done",
    }));
  }
  if (status === "awaiting_confirm") {
    return labels.map((label, index) => ({
      label,
      status: index < 3 ? "done" : "pending",
    }));
  }
  return labels.map((label, index) => ({
    label,
    status: index < 3 ? "done" : index === 3 ? "active" : "pending",
  }));
}

function getProgress(steps: TaskStepState[], status: string): number {
  if (status === "done") return 100;
  if (steps.length === 0) return 0;
  const completed = steps.filter((step) => step.status === "done").length;
  const active = steps.some((step) => step.status === "active") ? 0.5 : 0;
  return Math.max(6, Math.min(100, Math.round(((completed + active) / steps.length) * 100)));
}

function getCurrentStepMeta(steps: TaskStepState[]): { index: number; label: string } | null {
  const activeIndex = steps.findIndex((step) => step.status === "active");
  if (activeIndex >= 0) {
    return { index: activeIndex + 1, label: steps[activeIndex].label };
  }
  const failedIndex = steps.findIndex((step) => step.status === "failed");
  if (failedIndex >= 0) {
    return { index: failedIndex + 1, label: steps[failedIndex].label };
  }
  if (steps.length > 0) {
    return { index: steps.length, label: steps[steps.length - 1].label };
  }
  return null;
}

function getArtifactTone(fileType: string): string {
  if (fileType === "XLSX") return "bg-emerald-50 text-emerald-700";
  if (fileType === "PPTX") return "bg-orange-50 text-orange-700";
  if (fileType === "PDF") return "bg-fuchsia-50 text-fuchsia-700";
  return "bg-blue-50 text-blue-700";
}

function getToolChips(task: TaskEvent): string[] {
  const chips = ["office_cli"];
  if (task.input_sources?.some((source) => source.kind === "research")) chips.unshift("web_search");
  if (task.artifact_kind === "pptx") chips.push("layout_gen");
  if (task.artifact_kind === "docx") chips.push("docx_writer");
  return chips;
}

function getStepDetail(step: TaskStepState): string {
  if (step.status === "done") return "已完成";
  if (step.status === "active") return "进行中";
  if (step.status === "failed") return "已失败";
  return "等待执行";
}

function formatMs(ms: number): string {
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

function getCurrentStageLabel(task: TaskEvent): string {
  if (task.current_tool) return `正在执行 ${task.current_tool}`;
  const activeStep = task.steps?.find((s) => s.status === "active");
  return activeStep?.label || "处理中";
}

export default function StatePanel({
  sessionId,
  refreshKey = 0,
  liveTaskEvent = null,
}: StatePanelProps) {
  const [session, setSession] = useState<SessionDetail | null>(null);
  const [feedbackCategory, setFeedbackCategory] = useState<TaskFeedbackCategory | null>(null);
  const [feedbackComment, setFeedbackComment] = useState("");
  const [feedbackState, setFeedbackState] = useState<"idle" | "submitting" | "submitted" | "error">("idle");

  useEffect(() => {
    if (!sessionId) {
      setSession(null);
      return;
    }
    getSession(sessionId).then(setSession).catch(() => setSession(null));
  }, [sessionId, refreshKey]);

  // 轮询兜底：当任务状态为 executing 时，每 3 秒轮询一次
  useEffect(() => {
    if (!sessionId || !liveTaskEvent || liveTaskEvent.status !== "executing") return;

    const pollInterval = setInterval(async () => {
      const status = await getTaskStatus(sessionId, liveTaskEvent.task_id);
      if (status && status.status !== liveTaskEvent.status) {
        // 任务状态已更新，触发刷新
        getSession(sessionId).then(setSession).catch(() => {});
      }
    }, 3000);

    return () => clearInterval(pollInterval);
  }, [sessionId, liveTaskEvent?.status, liveTaskEvent?.task_id]);

  const taskHistory = useMemo(() => {
    const tasks = session?.tasks ?? [];
    if (!shouldShowInStatePanel(liveTaskEvent)) return tasks;
    return [liveTaskEvent, ...tasks.filter((task) => task.task_id !== liveTaskEvent.task_id)];
  }, [liveTaskEvent, session]);

  const currentTask = taskHistory[0] || null;
  const steps = currentTask
    ? currentTask.steps?.length
      ? currentTask.steps
      : getFallbackSteps(currentTask.status, currentTask.artifact_kind)
    : [];
  const progress = getProgress(steps, currentTask?.status || "");
  const currentStep = getCurrentStepMeta(steps);
  const fileType = currentTask ? getTaskFileType(currentTask) : "DOC";
  const taskOutputFile =
    currentTask?.result?.output_files?.[0] ||
    (currentTask?.output_target?.file_path
      ? {
          title: currentTask.output_target.title || "目标文件",
          file_path: currentTask.output_target.file_path,
          output_format: currentTask.output_target.output_format || fileType.toLowerCase(),
        }
      : null);
  const outputFiles = useMemo(() => {
    const files: OutputFileRef[] = [];
    if (taskOutputFile) files.push(taskOutputFile);
    for (const file of currentTask?.result?.output_files || []) files.push(file);
    for (const content of session?.contents || []) {
      if (!content.is_saved || !content.file_path) continue;
      files.push({
        content_id: content.id,
        title: content.title,
        file_path: content.file_path,
        output_format: content.output_format,
      });
    }
    return Array.from(new Map(files.map((file) => [file.file_path, file])).values());
  }, [currentTask, session, taskOutputFile]);
  const outputFile = outputFiles[0] || null;
  const toolChips = currentTask ? getToolChips(currentTask) : [];

  useEffect(() => {
    setFeedbackCategory(null);
    setFeedbackComment("");
    setFeedbackState("idle");
  }, [currentTask?.task_id]);

  async function sendFeedback() {
    if (!sessionId || !currentTask || !feedbackCategory) return;
    setFeedbackState("submitting");
    try {
      await submitTaskFeedback(sessionId, currentTask.task_id, feedbackCategory, feedbackComment);
      setFeedbackState("submitted");
    } catch {
      setFeedbackState("error");
    }
  }

  return (
    <aside className="flex w-[336px] flex-shrink-0 flex-col border-l border-[#ddd2bf] bg-[#efe7da] text-[#342c24]">
      {!currentTask ? (
        <div className="flex h-full items-center justify-center px-8 text-center">
          <div>
            <Circle size={24} className="mx-auto text-[#cdbba2]" />
            <p className="mt-4 text-[15px] text-[#8f7e69]">选择会话后，这里会显示处理进度与输出文件。</p>
          </div>
        </div>
      ) : (
        <>
          <div className="border-b border-[#ddd2bf] px-5 py-5">
            <div className="flex items-center justify-between">
              <h2 className="text-[16px] font-semibold tracking-tight">处理进度</h2>
              <div className="flex items-center gap-2 text-[11px] text-[#8f7e69]">
                <Clock3 size={13} />
                <span>{progress < 100 ? getCurrentStageLabel(currentTask) : "已完成"}</span>
              </div>
            </div>
            <div className="mt-5">
              <div className="mb-2 flex items-center justify-between text-[12px]">
                <span className="font-medium text-[#786857]">总体进度</span>
                <span className="font-semibold text-[#cf5b2c]">{progress}%</span>
              </div>
              <div className="h-3 overflow-hidden rounded-full bg-[#e7dccd]">
                <div
                  className="h-full rounded-full bg-[#cf5b2c] transition-all duration-500"
                  style={{ width: `${progress}%` }}
                />
              </div>
              {currentStep ? (
                <p className="mt-3 text-[13px] font-medium text-[#cf5b2c]">
                  步骤 {currentStep.index}/{steps.length} · {currentStep.label}
                </p>
              ) : null}
              {/* 当前执行工具 */}
              {currentTask.current_tool && (
                <div className="mt-2 flex items-center gap-2 text-[12px] text-[#cf5b2c]">
                  <Loader2 size={12} className="animate-spin" />
                  正在执行: {currentTask.current_tool}
                </div>
              )}
              {/* 阶段耗时 */}
              {currentTask.stage_timings_ms && Object.keys(currentTask.stage_timings_ms).length > 0 && (
                <div className="mt-2 text-[11px] text-[#8f7e69]">
                  {currentTask.stage_timings_ms.retrieval && (
                    <span>资料检索: {formatMs(currentTask.stage_timings_ms.retrieval)} </span>
                  )}
                  {currentTask.stage_timings_ms.synthesis && (
                    <span>内容整理: {formatMs(currentTask.stage_timings_ms.synthesis)} </span>
                  )}
                  {currentTask.stage_timings_ms.compose && (
                    <span>文件生成: {formatMs(currentTask.stage_timings_ms.compose)}</span>
                  )}
                </div>
              )}
            </div>
          </div>

          <div className="flex-1 overflow-y-auto">
            <section className="border-b border-[#ddd2bf] px-5 py-4">
              <h3 className="text-[12px] font-medium text-[#8f7e69]">工作流步骤</h3>
              <div className="mt-4 space-y-4">
                {steps.map((step, index) => (
                  <div key={`${step.label}-${index}`} className="flex gap-3">
                    <div className="flex w-5 flex-col items-center">
                      {step.status === "done" ? (
                        <CheckCircle2 size={16} className="text-[#cf5b2c]" />
                      ) : step.status === "active" ? (
                        <Loader2 size={16} className="animate-spin text-[#cf5b2c]" />
                      ) : step.status === "failed" ? (
                        <XCircle size={16} className="text-red-500" />
                      ) : (
                        <Circle size={16} className="text-[#ccbca5]" />
                      )}
                      {index < steps.length - 1 ? <div className="mt-2 h-8 w-px bg-[#ddcfbb]" /> : null}
                    </div>
                    <div className="min-w-0 flex-1 pb-2">
                      <div className="flex items-center justify-between gap-3">
                        <p
                          className={`text-[13px] font-semibold ${
                            step.status === "pending" ? "text-[#a4947d]" : "text-[#2f2922]"
                          }`}
                        >
                          {step.label}
                        </p>
                        <span className="text-[10px] text-[#9d8f7d]">{getStepDetail(step)}</span>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </section>

            <section className="border-b border-[#ddd2bf] px-5 py-4">
              <h3 className="text-[12px] font-medium text-[#8f7e69]">当前文件</h3>
              <div className="mt-3 rounded-2xl border border-[#e3d5c3] bg-white p-3 shadow-[0_1px_0_rgba(128,95,55,0.05)]">
                <div className="flex items-center gap-3">
                  <FileText size={15} className="text-[#2b8f63]" />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <p className="truncate text-[13px] font-semibold text-[#2f2922]">
                        {outputFile?.title || getTaskDisplayTitle(currentTask)}
                      </p>
                      <span className={`rounded-xl px-2 py-0.5 text-[10px] font-semibold ${getArtifactTone(fileType)}`}>
                        {fileType}
                      </span>
                    </div>
                    <p className="mt-1 text-[11px] leading-5 text-[#8d7f6d]">
                      {currentTask.message || "正在持续处理当前文件"}
                    </p>
                  </div>
                </div>
              </div>
            </section>

            <section className="border-b border-[#ddd2bf] px-5 py-4">
              <h3 className="text-[12px] font-medium text-[#8f7e69]">已用工具</h3>
              <div className="mt-3 flex flex-wrap gap-2">
                {toolChips.map((chip) => (
                  <span
                    key={chip}
                    className="rounded-xl border border-[#e5d7c5] bg-[#f8f2e8] px-2.5 py-1 font-mono text-[10px] text-[#735f4d]"
                  >
                    {chip}
                  </span>
                ))}
              </div>
            </section>

            {/* 校验结果 */}
            {currentTask.result?.verification?.checks && currentTask.result.verification.checks.length > 0 && (
              <section className="border-b border-[#ddd2bf] px-5 py-4">
                <h3 className="text-[12px] font-medium text-[#8f7e69]">校验结果</h3>
                <div className="mt-3 space-y-2">
                  {currentTask.result.verification.checks.map((check, index) => (
                    <div
                      key={`${check.name}-${index}`}
                      className="flex items-start gap-2 rounded-xl bg-[#f8f2e8] px-3 py-2"
                    >
                      {check.passed ? (
                        <CheckCircle2 size={14} className="mt-0.5 text-[#2b8f63]" />
                      ) : (
                        <XCircle size={14} className="mt-0.5 text-red-500" />
                      )}
                      <div className="min-w-0 flex-1">
                        <p className="text-[12px] font-medium text-[#2f2922]">{check.name}</p>
                        {check.detail && (
                          <p className="mt-0.5 text-[11px] text-[#8d7f6d]">{check.detail}</p>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              </section>
            )}

            {/* 错误信息 */}
            {currentTask.error && (
              <section className="border-b border-[#ddd2bf] px-5 py-4">
                <h3 className="text-[12px] font-medium text-red-500">错误信息</h3>
                <p className="mt-2 rounded-xl bg-red-50 px-3 py-2 text-[12px] text-red-600">
                  {currentTask.error_detail || currentTask.error}
                </p>
              </section>
            )}

            {currentTask.status === "done" && sessionId && (
              <section className="border-b border-[#ddd2bf] px-5 py-4">
                <h3 className="text-[12px] font-medium text-[#8f7e69]">成品反馈</h3>
                {feedbackState === "submitted" ? (
                  <p className="mt-3 rounded-xl bg-emerald-50 px-3 py-2 text-[12px] text-emerald-700">
                    已记录，后续会用于改进生成与校验规则。
                  </p>
                ) : (
                  <>
                    <div className="mt-3 flex flex-wrap gap-2">
                      {[
                        ["helpful", "有帮助"],
                        ["inaccurate", "内容不准确"],
                        ["formatting", "格式有问题"],
                      ].map(([category, label]) => (
                        <button
                          key={category}
                          onClick={() => {
                            setFeedbackCategory(category as TaskFeedbackCategory);
                            setFeedbackState("idle");
                          }}
                          className={`rounded-xl border px-2.5 py-1.5 text-[11px] font-medium transition ${
                            feedbackCategory === category
                              ? "border-[#cf5b2c] bg-[#fff0e7] text-[#b9471c]"
                              : "border-[#e5d7c5] bg-[#f8f2e8] text-[#735f4d] hover:border-[#d8bf9c]"
                          }`}
                        >
                          {label}
                        </button>
                      ))}
                    </div>
                    {feedbackCategory && (
                      <>
                        <textarea
                          value={feedbackComment}
                          onChange={(event) => setFeedbackComment(event.target.value.slice(0, 1000))}
                          placeholder="可选：补充具体问题，方便后续改进"
                          className="mt-3 min-h-20 w-full rounded-xl border border-[#e3d5c3] bg-white px-3 py-2 text-[12px] text-[#2f2922] outline-none placeholder:text-[#aa9c89] focus:border-[#cf5b2c]"
                        />
                        <button
                          onClick={sendFeedback}
                          disabled={feedbackState === "submitting"}
                          className="mt-2 rounded-xl bg-[#cf5b2c] px-3 py-2 text-[11px] font-medium text-white disabled:opacity-60"
                        >
                          {feedbackState === "submitting" ? "提交中…" : "提交反馈"}
                        </button>
                        {feedbackState === "error" && (
                          <p className="mt-2 text-[11px] text-red-600">提交失败，请稍后重试。</p>
                        )}
                      </>
                    )}
                  </>
                )}
              </section>
            )}

            <section className="px-5 py-4">
              <h3 className="text-[12px] font-medium text-[#8f7e69]">输出文件</h3>
              {outputFiles.length > 0 ? (
                <div className="mt-3 space-y-3">
                  {outputFiles.map((file) => (
                    <div key={file.file_path} className="rounded-2xl border border-[#e3d5c3] bg-white p-3 shadow-[0_1px_0_rgba(128,95,55,0.05)]">
                      <div className="flex items-center gap-3">
                        <FileText size={15} className="text-[#2b8f63]" />
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-2">
                            <p className="truncate text-[13px] font-semibold text-[#2f2922]">{file.title}</p>
                            <span className={`rounded-xl px-2 py-0.5 text-[10px] font-semibold ${getArtifactTone(file.output_format.toUpperCase())}`}>
                              {file.output_format.toUpperCase()}
                            </span>
                          </div>
                          <p className="mt-1 break-all text-[10px] leading-5 text-[#8d7f6d]">{file.file_path}</p>
                        </div>
                      </div>
                      {sessionId && file.content_id ? (
                        <button
                          onClick={() => downloadSessionContent(sessionId, file.content_id as string)}
                          className="mt-3 inline-flex items-center gap-2 rounded-xl border border-[#e6d8c6] bg-[#f8f2e8] px-3 py-2 text-[11px] font-medium text-[#5f4f41] transition hover:border-[#d8bf9c] hover:text-[#cf5b2c]"
                        >
                          <Download size={13} />
                          下载文件
                        </button>
                      ) : null}
                    </div>
                  ))}
                </div>
              ) : (
                <div className="mt-4 rounded-2xl border border-dashed border-[#dacdbb] px-4 py-6 text-[13px] text-[#978875]">
                  输出文件会在执行完成后显示。
                </div>
              )}
            </section>
          </div>
        </>
      )}
    </aside>
  );
}
