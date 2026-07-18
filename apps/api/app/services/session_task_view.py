"""
Session task view helpers.

把聊天消息里的任务事件整理成前端可直接消费的会话任务列表，
减少路由层和前端重复做状态推断。
"""

from packages.schemas.conversation import Message, Session
from packages.schemas.task import ConfirmationKind


def _should_include_session_task(task_event: dict | None) -> bool:
    if not task_event or not task_event.get("task_id"):
        return False
    runtime_mode = task_event.get("runtime_mode")
    if runtime_mode and runtime_mode != "document":
        return False
    confirmation_request = task_event.get("confirmation_request") or {}
    if confirmation_request.get("kind") == ConfirmationKind.AMBIGUITY_RESOLUTION.value:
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
