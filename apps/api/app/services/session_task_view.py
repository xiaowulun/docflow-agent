"""
Session task view helpers.

把聊天消息里的任务事件整理成前端可直接消费的会话任务列表，
减少路由层和前端重复做状态推断。
"""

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
                    "detail": f"已完成外部资料检索与结构化整理，并生成{' PPT' if is_ppt else ' Word 报告'}成品。",
                }
            ],
            "message": f"已完成外部资料检索、结构化整理和{' PPT 成品生成' if is_ppt else ' Word 报告生成'}。",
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

    return list(reversed(list(task_map.values())))
