"""
对话 API 路由

提供会话管理 + 发消息（驱动 agent 循环）的接口。
"""

import json
import re
from pathlib import Path
from time import perf_counter

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from apps.api.app.services.document_store import get_document_store
from apps.api.app.services.file_store import get_file_store
from apps.api.app.services.session_store import get_session_store
from apps.api.app.services.session_task_view import build_session_tasks
from apps.api.app.services.task_quality_store import get_task_quality_store
from apps.api.app.services.task_service import get_task_service
from config import settings
from packages.agent_core.conversation import ConversationAgent
from packages.schemas.conversation import Message, Session, SessionStatus
from packages.schemas.task import ConfirmationKind

router = APIRouter()


DOC_TASK_EXTENSIONS = {".doc", ".docx", ".xls", ".xlsx", ".pdf"}
APPROVE_WORDS = {"确认", "继续", "执行", "开始", "approve", "yes", "ok", "y"}
REJECT_WORDS = {"拒绝", "取消", "停止", "reject", "no", "n"}
MAX_FILE_CONTEXT_TOTAL = 12000
MAX_FILE_CONTEXT_PER_FILE = 3500

_agent: ConversationAgent | None = None


def get_agent() -> ConversationAgent:
    global _agent
    if _agent is None:
        _agent = ConversationAgent()
    return _agent


class CreateSessionRequest(BaseModel):
    title: str | None = None


class SendMessageRequest(BaseModel):
    content: str
    file_ids: list[str] = []  # 关联的文件 ID（可选）


class RenameSessionRequest(BaseModel):
    title: str


class ConfirmSessionTaskRequest(BaseModel):
    confirmed: bool
    user_input: str | None = None


class TaskFeedbackRequest(BaseModel):
    category: str
    helpful: bool | None = None
    comment: str | None = None


@router.post("/sessions")
async def create_session(req: CreateSessionRequest | None = None):
    """新建会话"""
    store = get_session_store()

    session = Session(
        title=req.title if req and req.title else "新会话",
        model=settings.llm_model,
    )
    store.create(session)

    return _session_detail(session)


@router.get("/sessions")
async def list_sessions():
    """会话列表，标签只基于已实际生成的输出文件。"""
    store = get_session_store()
    document_store = get_document_store()
    sessions = store.list_all()
    return [
        {
            "id": session.id,
            "title": session.title,
            "output_formats": _session_output_formats(session, document_store),
        }
        for session in sessions
    ]


def _session_output_formats(session: Session, document_store) -> list[str]:
    """Use artifacts, not user wording, as the source of sidebar file tags."""
    formats = {
        str(item.output_format).lower()
        for item in document_store.list_by_session(session.id)
        if item.is_saved and item.output_format
    }
    for task in build_session_tasks(session):
        for output in (task.get("result") or {}).get("output_files") or []:
            output_format = str(output.get("output_format") or "").lower()
            if output_format:
                formats.add(output_format)
    return sorted(formats)


@router.get("/sessions/{session_id}")
async def get_session(session_id: str):
    """获取单个会话详情（含消息历史）"""
    store = get_session_store()
    session = store.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")
    return _session_detail(session)


@router.get("/sessions/{session_id}/contents/{content_id}/download")
async def download_session_content(session_id: str, content_id: str):
    """下载会话内生成的结果文件"""
    store = get_session_store()
    session = store.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    document_store = get_document_store()
    content = document_store.get(content_id)
    if content is None or content.session_id != session_id or not content.file_path:
        raise HTTPException(status_code=404, detail="结果文件不存在")

    file_path = Path(content.file_path)
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="结果文件不存在")

    return FileResponse(
        path=str(file_path),
        filename=file_path.name,
        media_type="application/octet-stream",
    )


@router.delete("/sessions/{session_id}")
async def delete_session(session_id: str):
    """删除会话"""
    store = get_session_store()
    deleted = store.delete(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"deleted": True}


@router.patch("/sessions/{session_id}")
async def rename_session(session_id: str, req: RenameSessionRequest):
    """重命名会话"""
    store = get_session_store()
    session = store.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")
    session.title = req.title
    store.update(session_id)
    return _session_detail(session)


@router.post("/sessions/{session_id}/messages")
async def send_message(session_id: str, req: SendMessageRequest):
    """非流式聊天入口已下线，仅保留 SSE 流式接口。"""
    raise HTTPException(
        status_code=410,
        detail="当前仅支持流式聊天，请使用 /messages/stream 接口。",
    )


@router.post("/sessions/{session_id}/messages/stream")
async def send_message_stream(session_id: str, req: SendMessageRequest):
    """流式发消息（SSE）"""
    store = get_session_store()
    session = store.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    content = req.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="消息内容不能为空")

    file_context, file_info, document_records = _load_uploaded_files(req.file_ids)

    if document_records:

        def task_generator():
            try:
                _append_user_message(session, content, file_info)
                _persist_session(store, session)
                task_message = _create_document_task(
                    session,
                    content,
                    file_info,
                    document_records[0],
                    append_user_message=False,
                )
                if (
                    task_message
                    and task_message.metadata
                    and task_message.metadata.get("task_event")
                ):
                    yield _persisted_sse(
                        store,
                        session,
                        {
                            "type": "task_event",
                            "task": task_message.metadata["task_event"],
                        },
                    )
                yield _persisted_sse(store, session, {"type": "done"})
            except Exception as exc:
                session.status = SessionStatus.ERROR
                session.touch()
                yield _persisted_sse(store, session, {"type": "error", "message": str(exc)})

        return StreamingResponse(
            task_generator(),
            media_type="text/event-stream",
            headers=_stream_headers(),
        )

    pending_task_message = _find_pending_task_message(session)
    pending_task = (
        pending_task_message.metadata.get("task_event")
        if pending_task_message and pending_task_message.metadata
        else None
    )
    is_ambiguity_follow_up = (
        pending_task is not None
        and pending_task.get("confirmation_request", {}).get("kind")
        == ConfirmationKind.AMBIGUITY_RESOLUTION.value
    )
    confirmation_intent = _parse_confirmation_intent(content)
    is_task_confirmation = pending_task is not None and confirmation_intent is not None

    if is_ambiguity_follow_up or is_task_confirmation:

        def task_generator():
            live_task_id = pending_task["task_id"] if pending_task else f"session-task-{session_id}"
            try:
                if pending_task_message and pending_task_message.metadata.get("pending_file_write"):
                    agent = get_agent()
                    response_started_at = perf_counter()
                    reply, _results = agent._complete_pending_file_write(
                        session,
                        content,
                        response_started_at,
                    )
                    task_message = session.messages[-1]
                    task_event = (task_message.metadata or {}).get("task_event")
                    if task_event:
                        yield _persisted_sse(
                            store,
                            session,
                            {"type": "task_event", "task": task_event},
                        )
                    yield _persisted_sse(store, session, {"type": "text", "content": reply})
                    yield _persisted_sse(store, session, {"type": "done"})
                    return

                if pending_task_message and pending_task_message.metadata.get(
                    "office_task_payload"
                ):
                    if confirmation_intent:
                        agent = get_agent()
                        _append_user_message(session, content, [])
                        _persist_session(store, session)
                        for chunk in agent.stream_complete_pending_office_task(
                            session,
                            pending_task_message,
                            perf_counter(),
                        ):
                            if chunk == "\0DONE\0":
                                yield _persisted_sse(store, session, {"type": "done"})
                            elif chunk.startswith("\0TOOL_CALL_START:"):
                                tools_str = chunk[17:-1]
                                yield _persisted_sse(
                                    store,
                                    session,
                                    {"type": "tool_call", "tools": json.loads(tools_str)},
                                )
                            elif chunk.startswith("\0TOOL_RESULT:"):
                                parts = chunk[13:-1].split(":", 1)
                                tool_name = parts[0]
                                result = json.loads(parts[1])
                                yield _sse(
                                    {"type": "tool_result", "name": tool_name, "result": result}
                                )
                            elif chunk.startswith("\0TASK_EVENT:"):
                                task_event = json.loads(chunk[12:-1])
                                yield _sse({"type": "task_event", "task": task_event})
                            else:
                                yield _sse({"type": "text", "content": chunk})
                    else:
                        response_started_at = perf_counter()
                        _append_user_message(session, content, [])
                        _persist_session(store, session)
                        task_message = agent.reject_pending_office_task(
                            pending_task_message,
                            response_started_at,
                        )
                        session.messages.append(task_message)
                        session.status = SessionStatus.IDLE
                        session.touch()
                        yield _sse(
                            {"type": "task_event", "task": task_message.metadata["task_event"]}
                        )
                        yield _persisted_sse(store, session, {"type": "done"})
                    return

                if pending_task_message and pending_task_message.metadata.get(
                    "office_clarification_payload"
                ):
                    if confirmation_intent is False:
                        response_started_at = perf_counter()
                        _append_user_message(session, content, [])
                        _persist_session(store, session)
                        payload = dict(
                            pending_task_message.metadata.get("office_clarification_payload") or {}
                        )
                        task_message = Message(
                            role="assistant",
                            content=f"已停止《{payload.get('topic') or '当前文档'}》的需求确认。",
                            metadata={
                                "response_ms": max(
                                    1, round((perf_counter() - response_started_at) * 1000)
                                ),
                                "task_event": {
                                    "task_id": (pending_task or {}).get("task_id")
                                    or "office_clarification",
                                    "status": "rejected",
                                    "task_type": (pending_task or {}).get("task_type")
                                    or "Office 需求确认",
                                    "message": "已按你的要求停止本次需求确认。",
                                    "steps": [
                                        {"label": "确认主题与范围", "status": "done"},
                                        {"label": "任务已停止", "status": "failed"},
                                    ],
                                },
                            },
                        )
                        session.messages.append(task_message)
                        session.status = SessionStatus.IDLE
                        session.touch()
                        yield _sse(
                            {"type": "task_event", "task": task_message.metadata["task_event"]}
                        )
                        yield _persisted_sse(store, session, {"type": "done"})
                        return

                    _append_user_message(session, content, [])
                    _persist_session(store, session)
                    yield _persisted_sse(
                        store,
                        session,
                        {
                            "type": "task_event",
                            "task": _build_live_task_event(
                                task_id=str((pending_task or {}).get("task_id") or ""),
                                status="analyzing",
                                task_type=(pending_task or {}).get("task_type") or "文档任务",
                                plan_display=(pending_task or {}).get("plan_display", ""),
                                message="正在根据你的补充重新分析并补充资料…",
                                previous_task=pending_task,
                            ),
                        },
                    )
                    agent = get_agent()
                    for chunk in agent.stream_resume_pending_office_clarification(
                        session,
                        pending_task_message,
                        content,
                        perf_counter(),
                    ):
                        if chunk == "\0DONE\0":
                            yield _persisted_sse(store, session, {"type": "done"})
                        elif chunk.startswith("\0TOOL_CALL_START:"):
                            tools_str = chunk[17:-1]
                            yield _persisted_sse(
                                store,
                                session,
                                {"type": "tool_call", "tools": json.loads(tools_str)},
                            )
                        elif chunk.startswith("\0TOOL_RESULT:"):
                            parts = chunk[13:-1].split(":", 1)
                            tool_name = parts[0]
                            result = json.loads(parts[1])
                            yield _sse({"type": "tool_result", "name": tool_name, "result": result})
                        elif chunk.startswith("\0TASK_EVENT:"):
                            task_event = json.loads(chunk[12:-1])
                            yield _sse({"type": "task_event", "task": task_event})
                        else:
                            yield _sse({"type": "text", "content": chunk})
                    return

                initial_text = (
                    "正在根据你的补充重新分析文档..."
                    if is_ambiguity_follow_up
                    else "正在继续处理文档任务..."
                )
                initial_status = "analyzing" if is_ambiguity_follow_up else "executing"
                yield _persisted_sse(
                    store,
                    session,
                    {
                        "type": "task_event",
                        "task": _build_live_task_event(
                            task_id=live_task_id,
                            status=initial_status,
                            task_type=(pending_task or {}).get("task_type") or "文档任务",
                            plan_display=(pending_task or {}).get("plan_display", ""),
                            message=initial_text,
                        ),
                    },
                )
                task_message = _maybe_handle_task_message(
                    session,
                    content,
                    file_info,
                    document_records,
                )
                if (
                    task_message
                    and task_message.metadata
                    and task_message.metadata.get("task_event")
                ):
                    yield _persisted_sse(
                        store,
                        session,
                        {
                            "type": "task_event",
                            "task": task_message.metadata["task_event"],
                        },
                    )
                yield _persisted_sse(store, session, {"type": "done"})
            except Exception as exc:
                session.status = SessionStatus.ERROR
                session.touch()
                yield _persisted_sse(
                    store,
                    session,
                    {
                        "type": "task_event",
                        "task": _build_live_task_event(
                            task_id=live_task_id,
                            status="failed",
                            task_type=(pending_task or {}).get("task_type") or "文档任务",
                            plan_display=(pending_task or {}).get("plan_display", ""),
                            message="文档任务执行失败，请查看下方结果。",
                            error=str(exc),
                        ),
                    },
                )
                yield _persisted_sse(store, session, {"type": "error", "message": str(exc)})

        return StreamingResponse(
            task_generator(),
            media_type="text/event-stream",
            headers=_stream_headers(),
        )

    agent = get_agent()

    if _looks_like_direct_office_request(content):

        def direct_office_generator():
            response_started_at = perf_counter()
            try:
                _append_user_message(session, content, file_info)
                if session.title == "新会话" and len(session.messages) == 1:
                    session.title = content[:20] + ("..." if len(content) > 20 else "")
                session.status = SessionStatus.THINKING
                _persist_session(store, session)

                doc_kind, payload = agent._resolve_direct_document_request(session, content)
                if payload is None or doc_kind is None:
                    session.status = SessionStatus.IDLE
                    session.touch()
                    yield _persisted_sse(
                        store,
                        session,
                        {"type": "text", "content": "我还没拿到足够信息来生成文件，请补充主题。"},
                    )
                    yield _persisted_sse(store, session, {"type": "done"})
                    return

                reply = agent._apply_direct_document_payload(
                    session,
                    doc_kind=doc_kind,
                    payload=payload,
                    user_input=content,
                    response_started_at=response_started_at,
                )
                task_event = (session.messages[-1].metadata or {}).get("task_event")
                if task_event:
                    yield _persisted_sse(store, session, {"type": "task_event", "task": task_event})
                yield _persisted_sse(store, session, {"type": "text", "content": reply})
                yield _persisted_sse(store, session, {"type": "done"})
            except Exception as exc:
                session.status = SessionStatus.ERROR
                session.touch()
                yield _persisted_sse(
                    store,
                    session,
                    {"type": "error", "message": str(exc)},
                )

        return StreamingResponse(
            direct_office_generator(),
            media_type="text/event-stream",
            headers=_stream_headers(),
        )

    def event_generator():
        try:
            stream = agent.chat_stream(
                session,
                content,
                file_context,
                file_info=file_info,
            )
            _persist_session(store, session)
            for chunk in stream:
                if chunk == "\0DONE\0":
                    yield _persisted_sse(store, session, {"type": "done"})
                elif chunk.startswith("\0TOOL_CALL_START:"):
                    tools_str = chunk[17:-1]
                    yield _persisted_sse(
                        store, session, {"type": "tool_call", "tools": json.loads(tools_str)}
                    )
                elif chunk.startswith("\0TOOL_RESULT:"):
                    parts = chunk[13:-1].split(":", 1)
                    tool_name = parts[0]
                    result = json.loads(parts[1])
                    yield _sse({"type": "tool_result", "name": tool_name, "result": result})
                elif chunk.startswith("\0TASK_EVENT:"):
                    task_event = json.loads(chunk[12:-1])
                    yield _sse({"type": "task_event", "task": task_event})
                else:
                    yield _sse({"type": "text", "content": chunk})
        except Exception as exc:
            session.status = SessionStatus.ERROR
            session.touch()
            yield _persisted_sse(store, session, {"type": "error", "message": str(exc)})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers=_stream_headers(),
    )


@router.post("/sessions/{session_id}/tasks/{task_id}/confirm")
async def confirm_session_task(
    session_id: str,
    task_id: str,
    req: ConfirmSessionTaskRequest,
):
    """在会话流里确认或拒绝一个文档任务"""
    store = get_session_store()
    session = store.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    try:
        user_text = req.user_input
        if not user_text:
            user_text = "确认执行当前文档任务" if req.confirmed else "拒绝当前文档任务"
        pending_message = _find_pending_task_message(session, task_id=task_id)
        if (
            pending_message
            and pending_message.metadata.get("task_event", {}).get("task_id") == task_id
        ):
            response_started_at = perf_counter()
            agent = get_agent()
            if pending_message.metadata.get("pending_file_write"):
                completion = agent._complete_pending_file_write(
                    session,
                    user_text,
                    response_started_at,
                )
                if completion is None:
                    raise ValueError("没有找到待确认的文件写入任务")
                task_message = session.messages[-1]
            elif pending_message.metadata.get("office_task_payload"):
                _append_user_message(session, user_text, [])
                _persist_session(store, session)
                task_message = (
                    agent.complete_pending_office_task(
                        session,
                        pending_message,
                        response_started_at,
                    )
                    if req.confirmed
                    else agent.reject_pending_office_task(
                        pending_message,
                        response_started_at,
                    )
                )
                session.messages.append(task_message)
                session.status = (
                    SessionStatus.ERROR
                    if task_message.metadata.get("task_event", {}).get("status") == "failed"
                    else SessionStatus.IDLE
                )
            else:
                _append_user_message(session, user_text, [])
                _persist_session(store, session)
                task_message = _run_task_confirmation(
                    session,
                    task_id,
                    req.confirmed,
                    user_text=user_text,
                    resume_input=req.user_input,
                    task_snapshot=pending_message.metadata.get("task_event", {}).get(
                        "task_snapshot"
                    ),
                    append_user_message=False,
                )
        else:
            _append_user_message(session, user_text, [])
            _persist_session(store, session)
            task_message = _run_task_confirmation(
                session,
                task_id,
                req.confirmed,
                user_text=user_text,
                resume_input=req.user_input,
                task_snapshot=(
                    pending_message.metadata.get("task_event", {}).get("task_snapshot")
                    if pending_message
                    else None
                ),
                append_user_message=False,
            )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        session.status = SessionStatus.ERROR
        session.touch()
        _persist_session(store, session)
        raise HTTPException(status_code=500, detail=f"任务处理失败: {exc}") from exc

    _persist_session(store, session)
    return {"message": task_message.model_dump(), "session": _session_detail(session)}


@router.post("/sessions/{session_id}/tasks/{task_id}/confirm/stream")
async def confirm_session_task_stream(
    session_id: str,
    task_id: str,
    req: ConfirmSessionTaskRequest,
):
    """SSE 流式确认执行接口，实时返回任务执行进度"""
    store = get_session_store()
    session = store.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    pending_message = _find_pending_task_message(session, task_id=task_id)
    if (
        not pending_message
        or pending_message.metadata.get("task_event", {}).get("task_id") != task_id
    ):
        raise HTTPException(status_code=404, detail="任务不存在或已过期")

    def task_generator():
        live_task_id = task_id
        try:
            if pending_message.metadata.get("pending_file_write"):
                agent = get_agent()
                user_text = req.user_input or (
                    "确认执行当前文档任务" if req.confirmed else "拒绝当前文档任务"
                )
                reply, _results = agent._complete_pending_file_write(
                    session,
                    user_text,
                    perf_counter(),
                )
                task_message = session.messages[-1]
                task_event = (task_message.metadata or {}).get("task_event")
                if task_event:
                    yield _persisted_sse(
                        store,
                        session,
                        {"type": "task_event", "task": task_event},
                    )
                yield _persisted_sse(store, session, {"type": "text", "content": reply})
                yield _persisted_sse(store, session, {"type": "done"})
                return

            if not pending_message.metadata.get("office_task_payload"):
                user_text = req.user_input or (
                    "确认执行当前文档任务" if req.confirmed else "拒绝当前文档任务"
                )
                _append_user_message(session, user_text, [])
                _persist_session(store, session)
                task_message = _run_task_confirmation(
                    session,
                    task_id,
                    req.confirmed,
                    user_text=user_text,
                    resume_input=req.user_input,
                    task_snapshot=pending_message.metadata.get("task_event", {}).get(
                        "task_snapshot"
                    ),
                    append_user_message=False,
                )
                session.status = (
                    SessionStatus.ERROR
                    if task_message.metadata.get("task_event", {}).get("status") == "failed"
                    else SessionStatus.IDLE
                )
                session.touch()
                yield _persisted_sse(
                    store,
                    session,
                    {"type": "task_event", "task": task_message.metadata["task_event"]},
                )
                yield _persisted_sse(
                    store,
                    session,
                    {"type": "text", "content": task_message.content},
                )
                yield _persisted_sse(store, session, {"type": "done"})
                return

            if req.confirmed:
                # 复用已有的流式执行方法
                agent = get_agent()
                user_text = req.user_input or "确认执行当前文档任务"
                _append_user_message(session, user_text, [])
                _persist_session(store, session)
                from apps.api.app.services.session_task_view import update_active_task

                for chunk in agent.stream_complete_pending_office_task(
                    session, pending_message, perf_counter()
                ):
                    if chunk == "\0DONE\0":
                        # 清除活跃任务状态
                        from apps.api.app.services.session_task_view import clear_active_task

                        clear_active_task(live_task_id)
                        yield _persisted_sse(store, session, {"type": "done"})
                    elif chunk.startswith("\0TOOL_CALL_START:"):
                        tools_str = chunk[17:-1]
                        yield _persisted_sse(
                            store,
                            session,
                            {"type": "tool_call", "tools": json.loads(tools_str)},
                        )
                    elif chunk.startswith("\0TOOL_RESULT:"):
                        parts = chunk[13:-1].split(":", 1)
                        tool_name = parts[0]
                        result = json.loads(parts[1])
                        yield _sse({"type": "tool_result", "name": tool_name, "result": result})
                    elif chunk.startswith("\0TASK_EVENT:"):
                        task_event = json.loads(chunk[12:-1])
                        # 更新活跃任务状态
                        update_active_task(live_task_id, task_event)
                        yield _sse({"type": "task_event", "task": task_event})
                    else:
                        yield _sse({"type": "text", "content": chunk})
            else:
                # 拒绝任务
                agent = get_agent()
                user_text = req.user_input or "拒绝当前文档任务"
                _append_user_message(session, user_text, [])
                _persist_session(store, session)
                task_message = agent.reject_pending_office_task(pending_message, perf_counter())
                session.messages.append(task_message)
                session.status = SessionStatus.IDLE
                session.touch()
                # 清除活跃任务状态
                from apps.api.app.services.session_task_view import clear_active_task

                clear_active_task(live_task_id)
                yield _sse({"type": "task_event", "task": task_message.metadata["task_event"]})
                yield _sse({"type": "text", "content": task_message.content})
                yield _persisted_sse(store, session, {"type": "done"})

        except Exception as exc:
            session.status = SessionStatus.ERROR
            session.touch()
            yield _persisted_sse(
                store,
                session,
                {
                    "type": "task_event",
                    "task": _build_live_task_event(
                        task_id=live_task_id,
                        status="failed",
                        task_type="Office 任务",
                        message="任务执行失败",
                        error=str(exc),
                    ),
                },
            )
            yield _persisted_sse(store, session, {"type": "error", "message": str(exc)})

    return StreamingResponse(
        task_generator(),
        media_type="text/event-stream",
        headers=_stream_headers(),
    )


@router.get("/sessions/{session_id}/tasks/{task_id}/status")
async def get_task_status(session_id: str, task_id: str):
    """查询任务实时状态（轮询兜底）"""
    store = get_session_store()
    session = store.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    # 优先从活跃任务状态获取
    from apps.api.app.services.session_task_view import get_active_task

    active_task = get_active_task(task_id)
    if active_task:
        return active_task

    # 从消息历史中查找
    for message in reversed(session.messages):
        task_event = message.metadata.get("task_event") if message.metadata else None
        if task_event and task_event.get("task_id") == task_id:
            return task_event

    raise HTTPException(status_code=404, detail="任务不存在")


@router.get("/sessions/{session_id}/tasks/{task_id}/quality")
async def get_task_quality(session_id: str, task_id: str):
    """读取任务校验结果与已提交的用户反馈。"""
    session = _get_session_task_owner(session_id, task_id)
    quality_store = get_task_quality_store()
    task_event = _find_task_event(session, task_id)
    if task_event:
        quality_store.upsert_task_event(task_event, session_id=session_id)
    quality = quality_store.get_quality(task_id)
    if quality is None:
        raise HTTPException(status_code=404, detail="任务质量记录不存在")
    return quality


@router.post("/sessions/{session_id}/tasks/{task_id}/feedback")
async def submit_task_feedback(
    session_id: str,
    task_id: str,
    request: TaskFeedbackRequest,
):
    """保存单用户本地使用中的成品质量反馈。"""
    allowed_categories = {"helpful", "inaccurate", "formatting", "other"}
    if request.category not in allowed_categories:
        raise HTTPException(status_code=422, detail="不支持的反馈类型")
    if request.comment and len(request.comment) > 1000:
        raise HTTPException(status_code=422, detail="反馈说明不能超过 1000 个字符")

    session = _get_session_task_owner(session_id, task_id)
    task_event = _find_task_event(session, task_id)
    if task_event is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    quality_store = get_task_quality_store()
    quality_store.upsert_task_event(task_event, session_id=session_id)
    helpful = request.helpful if request.helpful is not None else request.category == "helpful"
    try:
        feedback = quality_store.add_feedback(
            task_id=task_id,
            session_id=session_id,
            category=request.category,
            helpful=helpful,
            comment=request.comment.strip() if request.comment else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return feedback


def _load_uploaded_files(file_ids: list[str]) -> tuple[str, list[dict], list]:
    file_context = ""
    file_info: list[dict] = []
    document_records = []
    file_store = get_file_store()

    for file_id in file_ids:
        record = file_store.get_file(file_id)
        if not record:
            continue

        info = {
            "id": record.id,
            "filename": record.original_name,
            "file_type": record.file_type,
            "extension": record.extension,
            "size_bytes": record.size_bytes,
        }
        file_info.append(info)

        if record.extension in DOC_TASK_EXTENSIONS:
            document_records.append(record)

        if record.file_type == "image":
            file_context += f"\n[图片: {record.original_name}]\n"
        elif record.extracted_text:
            extracted = record.extracted_text.strip()
            if len(extracted) > MAX_FILE_CONTEXT_PER_FILE:
                extracted = (
                    extracted[:MAX_FILE_CONTEXT_PER_FILE].rstrip() + "\n[已截断，避免上下文过长]"
                )
            remaining = MAX_FILE_CONTEXT_TOTAL - len(file_context)
            if remaining <= 0:
                break
            chunk = f"\n[文件: {record.original_name}]\n{extracted}\n"
            if len(chunk) > remaining:
                chunk = chunk[:remaining].rstrip() + "\n[总上下文已截断]"
                file_context += chunk
                break
            file_context += chunk

    return file_context, file_info, document_records


def _maybe_handle_task_message(
    session: Session,
    content: str,
    file_info: list[dict],
    document_records: list,
) -> Message | None:
    if document_records:
        return _create_document_task(session, content, file_info, document_records[0])

    pending_task_message = _find_pending_task_message(session)
    pending_task = (
        pending_task_message.metadata.get("task_event")
        if pending_task_message and pending_task_message.metadata
        else None
    )
    if pending_task is None:
        return None

    if pending_task_message and pending_task_message.metadata.get("office_clarification_payload"):
        response_started_at = perf_counter()
        payload = dict(pending_task_message.metadata.get("office_clarification_payload") or {})
        if _parse_confirmation_intent(content) is False:
            _append_user_message(session, content, [])
            task_message = Message(
                role="assistant",
                content=f"已停止《{payload.get('topic') or '当前文档'}》的需求确认。",
                metadata={
                    "response_ms": max(1, round((perf_counter() - response_started_at) * 1000)),
                    "task_event": {
                        "task_id": pending_task.get("task_id") or "office_clarification",
                        "status": "rejected",
                        "task_type": pending_task.get("task_type") or "Office 需求确认",
                        "message": "已按你的要求停止本次需求确认。",
                        "steps": [
                            {"label": "确认主题与范围", "status": "done"},
                            {"label": "任务已停止", "status": "failed"},
                        ],
                    },
                },
            )
            session.messages.append(task_message)
            session.status = SessionStatus.IDLE
            return task_message
        _append_user_message(session, content, [])
        task_message = get_agent().resume_pending_office_clarification(
            session,
            pending_task_message,
            content,
            response_started_at,
        )
        session.messages.append(task_message)
        session.status = (
            SessionStatus.AWAITING_CONFIRMATION
            if task_message.metadata.get("task_event", {}).get("status") == "awaiting_confirm"
            else SessionStatus.IDLE
        )
        return task_message

    if pending_task_message and pending_task_message.metadata.get("office_task_payload"):
        confirmed = _parse_confirmation_intent(content)
        if confirmed is None:
            return None
        response_started_at = perf_counter()
        _append_user_message(session, content, [])
        if confirmed:
            task_message = get_agent().complete_pending_office_task(
                session,
                pending_task_message,
                response_started_at,
            )
        else:
            task_message = get_agent().reject_pending_office_task(
                pending_task_message,
                response_started_at,
            )
        session.messages.append(task_message)
        session.status = (
            SessionStatus.ERROR
            if task_message.metadata.get("task_event", {}).get("status") == "failed"
            else SessionStatus.IDLE
        )
        return task_message

    confirmation_request = pending_task.get("confirmation_request") or {}
    kind = confirmation_request.get("kind")

    if kind == ConfirmationKind.AMBIGUITY_RESOLUTION.value:
        return _run_task_confirmation(
            session,
            pending_task["task_id"],
            True,
            user_text=content,
            resume_input=content,
            task_snapshot=pending_task.get("task_snapshot"),
        )

    confirmed = _parse_confirmation_intent(content)
    if confirmed is None:
        return None

    return _run_task_confirmation(
        session,
        pending_task["task_id"],
        confirmed,
        user_text=content,
        task_snapshot=pending_task.get("task_snapshot"),
    )


def _create_document_task(
    session: Session,
    user_input: str,
    file_info: list[dict],
    document_record,
    *,
    append_user_message: bool = True,
) -> Message:
    response_started_at = perf_counter()
    if append_user_message:
        _append_user_message(session, user_input, file_info)
    response = get_task_service().create_and_plan(
        document_record.file_path,
        user_input,
    )
    task_message = _build_task_message(
        response,
        response_ms=max(1, round((perf_counter() - response_started_at) * 1000)),
    )
    session.messages.append(task_message)
    _sync_session_status(session, response["status"])
    return task_message


def _run_task_confirmation(
    session: Session,
    task_id: str,
    confirmed: bool,
    user_text: str,
    resume_input: str | None = None,
    task_snapshot: dict | None = None,
    *,
    append_user_message: bool = True,
) -> Message:
    response_started_at = perf_counter()
    if append_user_message:
        _append_user_message(session, user_text, [])
    response = get_task_service().confirm_and_execute(
        task_id,
        confirmed,
        user_input=resume_input,
        task_snapshot=task_snapshot,
    )
    task_message = _build_task_message(
        response,
        response_ms=max(1, round((perf_counter() - response_started_at) * 1000)),
    )
    session.messages.append(task_message)
    _sync_session_status(session, response["status"])
    return task_message


def _append_user_message(
    session: Session,
    content: str,
    file_info: list[dict],
) -> None:
    metadata = {"files": file_info} if file_info else {}
    session.messages.append(
        Message(
            role="user",
            content=content,
            metadata=metadata,
        )
    )


def _find_pending_task_event(session: Session) -> dict | None:
    pending_message = _find_pending_task_message(session)
    if not pending_message:
        return None
    return pending_message.metadata.get("task_event")


def _find_pending_task_message(session: Session, task_id: str | None = None) -> Message | None:
    for message in reversed(session.messages):
        task_event = message.metadata.get("task_event") if message.metadata else None
        if not task_event or task_event.get("status") != "awaiting_confirm":
            continue
        if task_id and task_event.get("task_id") != task_id:
            continue
        if task_event:
            return message
    return None


def _find_task_event(session: Session, task_id: str) -> dict | None:
    for message in reversed(session.messages):
        metadata = message.metadata or {}
        task_event = metadata.get("task_event")
        if task_event and task_event.get("task_id") == task_id:
            return task_event
    return None


def _get_session_task_owner(session_id: str, task_id: str) -> Session:
    store = get_session_store()
    session = store.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    if _find_task_event(session, task_id) is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return session


def _parse_confirmation_intent(content: str) -> bool | None:
    normalized = content.strip().lower().rstrip("。.!！?？")
    if normalized in APPROVE_WORDS:
        return True
    if normalized in REJECT_WORDS:
        return False
    return None


def _looks_like_direct_office_request(content: str) -> bool:
    text = content or ""
    has_kind = bool(
        re.search(
            r"(ppt|PPT|幻灯片|powerpoint|word|Word|WORD|docx|Docx|文档|报告)",
            text,
        )
    )
    has_action = bool(re.search(r"(制作|生成|创建|整理|做|写|重做|重生成|重新生成)", text))
    return has_kind and has_action


def _build_task_message(task_response: dict, response_ms: int | None = None) -> Message:
    task_event = _build_task_event(task_response)
    return Message(
        role="assistant",
        content=_build_task_summary(task_event),
        metadata={
            "task_event": task_event,
            **({"response_ms": response_ms} if response_ms is not None else {}),
        },
    )


def _build_task_summary(task_event: dict) -> str:
    confirmation_request = task_event.get("confirmation_request") or {}
    kind = confirmation_request.get("kind")
    status = task_event.get("status")

    if status == "awaiting_confirm" and kind == ConfirmationKind.AMBIGUITY_RESOLUTION.value:
        return "文档任务存在歧义，需要你补充说明后我再继续分析。"
    if status == "awaiting_confirm":
        return "我已经分析了文档并生成执行计划，请确认后继续。"
    if status == "done":
        return "文档任务已执行完成。"
    if status == "rejected":
        return "文档任务已按你的要求停止。"
    if status == "failed":
        return "文档任务执行失败，请查看下方结果。"
    if status == "planned":
        return "文档任务已重新规划。"
    return "文档任务状态已更新。"


def _build_task_event(task_response: dict) -> dict:
    status = task_response["status"]
    task_event = {
        "task_id": task_response["task_id"],
        "status": status,
        "task_type": task_response.get("task_type"),
        "runtime_mode": task_response.get("runtime_mode"),
        "execution_path": task_response.get("execution_path"),
        "artifact_kind": task_response.get("artifact_kind"),
        "input_sources": task_response.get("input_sources"),
        "output_target": task_response.get("output_target"),
        "task_snapshot": task_response.get("task_snapshot"),
        "steps": task_response.get("steps") or _build_task_steps(status),
        "plan_display": task_response.get("plan_display", ""),
        "confirmation_request": task_response.get("confirmation_request"),
        "result": task_response.get("result"),
        "message": task_response.get("message"),
        "error": task_response.get("error"),
    }
    if not task_event["message"]:
        task_event["message"] = _build_task_summary(task_event)
    return task_event


def _build_live_task_event(
    *,
    task_id: str,
    status: str,
    task_type: str,
    message: str,
    plan_display: str = "",
    error: str | None = None,
    previous_task: dict | None = None,
) -> dict:
    previous_task = previous_task or {}
    return _build_task_event(
        {
            "task_id": task_id,
            "status": status,
            "task_type": task_type,
            "plan_display": plan_display,
            "message": message,
            "error": error,
            "artifact_kind": previous_task.get("artifact_kind"),
            "input_sources": previous_task.get("input_sources"),
            "output_target": previous_task.get("output_target"),
        }
    )


def _build_task_steps(status: str) -> list[dict]:
    step_map = {
        "created": [
            {"label": "任务创建", "status": "done"},
        ],
        "analyzing": [
            {"label": "任务创建", "status": "done"},
            {"label": "分析文档", "status": "active"},
            {"label": "生成计划", "status": "pending"},
        ],
        "planned": [
            {"label": "任务创建", "status": "done"},
            {"label": "分析文档", "status": "done"},
            {"label": "生成计划", "status": "done"},
            {"label": "等待确认", "status": "pending"},
        ],
        "awaiting_confirm": [
            {"label": "任务创建", "status": "done"},
            {"label": "分析文档", "status": "done"},
            {"label": "生成计划", "status": "done"},
            {"label": "等待确认", "status": "active"},
        ],
        "executing": [
            {"label": "任务创建", "status": "done"},
            {"label": "分析文档", "status": "done"},
            {"label": "生成计划", "status": "done"},
            {"label": "确认执行", "status": "done"},
            {"label": "执行操作", "status": "active"},
            {"label": "验证结果", "status": "pending"},
        ],
        "verifying": [
            {"label": "任务创建", "status": "done"},
            {"label": "分析文档", "status": "done"},
            {"label": "生成计划", "status": "done"},
            {"label": "确认执行", "status": "done"},
            {"label": "执行操作", "status": "done"},
            {"label": "验证结果", "status": "active"},
        ],
        "done": [
            {"label": "任务创建", "status": "done"},
            {"label": "分析文档", "status": "done"},
            {"label": "生成计划", "status": "done"},
            {"label": "确认执行", "status": "done"},
            {"label": "执行操作", "status": "done"},
            {"label": "验证结果", "status": "done"},
        ],
        "failed": [
            {"label": "任务创建", "status": "done"},
            {"label": "处理失败", "status": "failed"},
        ],
        "rejected": [
            {"label": "任务创建", "status": "done"},
            {"label": "等待确认", "status": "done"},
            {"label": "任务已停止", "status": "failed"},
        ],
    }
    return step_map.get(status, [])


def _sync_session_status(session: Session, task_status: str) -> None:
    if task_status == "awaiting_confirm":
        session.status = SessionStatus.AWAITING_CONFIRMATION
    elif task_status == "failed":
        session.status = SessionStatus.ERROR
    else:
        session.status = SessionStatus.IDLE


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _persist_session(store, session: Session) -> None:
    quality_store = get_task_quality_store()
    for message in session.messages:
        task_event = (message.metadata or {}).get("task_event")
        if task_event:
            quality_store.upsert_task_event(task_event, session_id=session.id)
    if hasattr(store, "save"):
        store.save(session)
        return
    store.update(session.id)


def _persisted_sse(store, session: Session, payload: dict) -> str:
    _persist_session(store, session)
    return _sse(payload)


def _stream_headers() -> dict[str, str]:
    return {
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
    }


def _session_detail(session: Session) -> dict:
    """把 Session 序列化成前端需要的结构"""
    document_store = get_document_store()
    contents = document_store.list_by_session(session.id)
    return {
        "id": session.id,
        "title": session.title,
        "status": session.status.value,
        "model": session.model,
        "messages": [m.model_dump() for m in session.messages],
        "tasks": build_session_tasks(session),
        "contents": [
            {
                "id": item.id,
                "title": item.title,
                "content": item.content,
                "content_type": item.content_type,
                "output_format": item.output_format,
                "is_saved": item.is_saved,
                "file_path": item.file_path,
                "createdAt": item.created_at.isoformat(),
                "updatedAt": item.updated_at.isoformat(),
            }
            for item in contents
        ],
        "createdAt": session.created_at.isoformat(),
        "updatedAt": session.updated_at.isoformat(),
    }
