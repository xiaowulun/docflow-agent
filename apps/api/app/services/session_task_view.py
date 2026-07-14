"""
Session task view helpers.

把聊天消息里的任务事件整理成前端可直接消费的会话任务列表，
减少路由层和前端重复做状态推断。
"""

import json
from pathlib import Path

from packages.schemas.conversation import Message, Session
from packages.schemas.task import ConfirmationKind


def _is_clarification_task(task_event: dict | None) -> bool:
    if not task_event:
        return False
    confirmation_request = task_event.get("confirmation_request") or {}
    task_type = str(task_event.get("task_type") or "")
    task_id = str(task_event.get("task_id") or "")
    return (
        confirmation_request.get("kind") == ConfirmationKind.AMBIGUITY_RESOLUTION.value
        or "_clarify" in task_id
        or "需求确认" in task_type
    )


def _should_include_session_task(task_event: dict | None) -> bool:
    if not task_event or not task_event.get("task_id"):
        return False
    runtime_mode = task_event.get("runtime_mode")
    if runtime_mode and runtime_mode != "document":
        return False
    if _is_clarification_task(task_event):
        return False

    confirmation_request = task_event.get("confirmation_request") or {}
    if (
        task_event.get("status") in {"planned", "awaiting_confirm"}
        and confirmation_request.get("kind") == ConfirmationKind.PLAN_REVIEW.value
    ):
        return False
    return True


def _merge_task_output_files(task_event: dict, message: Message | None = None) -> dict:
    fallback_output_files = []
    if message and message.metadata:
        fallback_output_files = list(message.metadata.get("output_files") or [])
    if not fallback_output_files:
        return task_event

    result = dict(task_event.get("result") or {"success": True})
    if result.get("output_files"):
        return task_event

    merged = dict(task_event)
    merged["result"] = {
        **result,
        "output_files": fallback_output_files,
    }
    return merged


def _build_session_task_fallback(messages: list[Message]) -> dict | None:
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        metadata = message.metadata or {}
        mode = str(metadata.get("processing_mode") or "")
        if not mode.startswith("evidence_"):
            continue
        output_files = list(metadata.get("output_files") or [])
        if not output_files and "已为你生成" not in message.content:
            continue

        is_ppt = mode == "evidence_ppt"
        focus_label = "研究型" if metadata.get("content_focus") == "research" else "资料增强型"
        return {
            "task_id": f"office-fallback-{index}",
            "status": "done",
            "task_type": f"{focus_label}{'PPT' if is_ppt else 'Word 报告'}",
            "runtime_mode": "document",
            "execution_path": "research_then_document",
            "artifact_kind": "pptx" if is_ppt else "docx",
            "input_sources": [
                {
                    "kind": "research",
                    "label": "外部资料",
                    "detail": "已完成外部资料检索与结构化整理，并生成"
                    f"{' PPT' if is_ppt else ' Word 报告'}成品。",
                }
            ],
            "message": "已完成外部资料检索、结构化整理和"
            f"{' PPT 成品生成' if is_ppt else ' Word 报告生成'}。",
            "steps": [
                {"label": "检索外部资料", "status": "done"},
                {"label": "结构化整理", "status": "done"},
                {"label": "生成演示文稿" if is_ppt else "生成文档成品", "status": "done"},
                {"label": "落盘与结果校验", "status": "done"},
            ],
            "result": {
                "success": True,
                "output_files": output_files,
            },
        }
    return None


def _build_tool_output_fallback(messages: list[Message]) -> dict | None:
    """Expose direct chat-tool file creation in the same task view as Office flows."""
    output_files: list[dict] = []
    for message in reversed(messages):
        if message.role != "tool":
            continue
        try:
            result = json.loads(message.content)
        except (TypeError, json.JSONDecodeError):
            continue
        if not isinstance(result, dict) or not result.get("file_path") or result.get("error"):
            continue
        file_path = str(result["file_path"])
        output_format = str(
            result.get("format") or Path(file_path).suffix.lstrip(".") or "docx"
        ).lower()
        output_files.append(
            {
                "content_id": result.get("content_id") or result.get("id"),
                "title": str(result.get("title") or Path(file_path).stem),
                "file_path": file_path,
                "output_format": output_format,
            }
        )
    if not output_files:
        return None

    unique_files = list({item["file_path"]: item for item in output_files}.values())
    latest = unique_files[0]
    artifact_kind = latest["output_format"]
    return {
        "task_id": f"direct-file-output-{latest['file_path']}",
        "status": "done",
        "task_type": f"{artifact_kind.upper()} 文件生成",
        "runtime_mode": "document",
        "execution_path": "direct_chat_tool",
        "artifact_kind": artifact_kind,
        "message": "文件已生成并完成基础校验。",
        "steps": [
            {"label": "整理内容", "status": "done"},
            {"label": "生成文件", "status": "done"},
            {"label": "输出校验", "status": "done"},
        ],
        "result": {"success": True, "output_files": unique_files},
    }


def _build_pending_file_write_task(messages: list[Message]) -> dict | None:
    """Keep the progress panel informative while a chat-originated file write waits."""
    for index, message in enumerate(reversed(messages)):
        metadata = message.metadata or {}
        pending = metadata.get("pending_file_write") or {}
        calls = pending.get("tool_calls") or []
        if not calls:
            continue
        document_job = metadata.get("document_job") or pending.get("document_job") or {}
        first_call = calls[0]
        name = str(first_call.get("name") or "")
        arguments = first_call.get("arguments") or {}
        if name == "create_presentation_from_outline":
            output_format = "pptx"
        elif name == "render_document_template":
            output_format = (
                "pptx" if str(arguments.get("template_id") or "").endswith("pptx") else "docx"
            )
        else:
            output_format = str(
                arguments.get("format") or name.removeprefix("create_") or "docx"
            ).lower()
        return {
            "task_id": str(document_job.get("job_id") or f"pending-file-write-{index}"),
            "status": "awaiting_confirm",
            "task_type": f"{output_format.upper()} 文件生成",
            "runtime_mode": "document",
            "execution_path": "direct_chat_tool",
            "artifact_kind": output_format,
            "message": "内容已准备，正在等待写入文件确认。",
            "steps": [
                {"label": "整理内容", "status": "done"},
                {"label": "等待写入确认", "status": "active"},
                {"label": "生成并校验文件", "status": "pending"},
            ],
            "output_target": {
                "title": str(
                    document_job.get("topic")
                    or arguments.get("title")
                    or arguments.get("filename")
                    or "待生成文件"
                ),
                "output_format": str(document_job.get("output_format") or output_format),
            },
        }
    return None


def build_session_tasks(session: Session) -> list[dict]:
    task_map: dict[str, dict] = {}

    for message in session.messages:
        metadata = message.metadata or {}
        task_event = metadata.get("task_event")
        if not _should_include_session_task(task_event):
            continue
        enriched = _merge_task_output_files(dict(task_event), message)
        task_id = str(enriched["task_id"])
        task_map.pop(task_id, None)
        task_map[task_id] = enriched

    fallback = _build_session_task_fallback(session.messages)
    if fallback and fallback["task_id"] not in task_map:
        task_map[fallback["task_id"]] = fallback

    tool_output_fallback = _build_tool_output_fallback(session.messages)
    if tool_output_fallback and tool_output_fallback["task_id"] not in task_map:
        task_map[tool_output_fallback["task_id"]] = tool_output_fallback

    pending_file_write = _build_pending_file_write_task(session.messages)
    if pending_file_write and pending_file_write["task_id"] not in task_map:
        task_map[pending_file_write["task_id"]] = pending_file_write

    return list(reversed(list(task_map.values())))


# ──────────────────────────────────────────────────────────────
# 活跃任务状态存储（用于轮询兜底）
# ──────────────────────────────────────────────────────────────

_active_tasks: dict[str, dict] = {}


def update_active_task(task_id: str, task_event: dict) -> None:
    """更新活跃任务状态"""
    _active_tasks[task_id] = {
        **task_event,
        "updated_at": __import__("datetime").datetime.now().isoformat(),
    }


def get_active_task(task_id: str) -> dict | None:
    """获取活跃任务状态"""
    return _active_tasks.get(task_id)


def clear_active_task(task_id: str) -> None:
    """清除已完成的任务"""
    _active_tasks.pop(task_id, None)


def get_all_active_tasks() -> dict[str, dict]:
    """获取所有活跃任务状态"""
    return dict(_active_tasks)
