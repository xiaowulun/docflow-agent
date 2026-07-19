import asyncio
import json

import pytest

from apps.api.app.routers import chat as chat_router
from apps.api.app.services.session_store import SessionStore
from apps.api.app.services.task_quality_store import TaskQualityStore
from packages.schemas.conversation import Message, Session, SessionStatus


@pytest.mark.parametrize(
    ("confirmed", "expected_text", "expected_status"),
    [
        (True, "确认", "done"),
        (False, "取消", "rejected"),
    ],
)
def test_confirm_session_task_handles_pending_chat_file_write(
    tmp_path, monkeypatch, confirmed, expected_text, expected_status
):
    store = SessionStore(storage_dir=tmp_path / "sessions")
    session = store.create(Session(title="test", model="m"))
    session.messages.append(
        Message(
            role="assistant",
            content="内容已准备好，等待确认。",
            metadata={
                "document_task": {
                    "tool_calls": [
                        {
                            "id": "write-1",
                            "name": "create_presentation_from_outline",
                            "arguments": {"title": "AI 行业影响"},
                        }
                    ]
                },
                "task_event": {
                    "task_id": "file-write-123",
                    "status": "awaiting_confirm",
                    "task_type": "文件写入",
                    "confirmation_request": {"kind": "plan_review"},
                },
            },
        )
    )
    store.update(session.id)
    calls = []

    class StubAgent:
        def _complete_document_task(self, current_session, user_input, _started_at):
            calls.append(user_input)
            pending = current_session.messages[-1]
            pending.metadata["document_task"] = {}
            current_session.messages.append(Message(role="user", content=user_input))
            current_session.messages.append(
                Message(
                    role="assistant",
                    content="已完成" if user_input == "确认" else "已取消",
                    metadata={
                        "task_event": {
                            "task_id": "file-write-123",
                            "status": "done" if user_input == "确认" else "rejected",
                            "task_type": "文件写入",
                        }
                    },
                )
            )
            current_session.status = SessionStatus.IDLE
            return current_session.messages[-1].content, []

        def complete_document_task(
            self, current_session, pending_message, started_at, *, confirmed, user_input
        ):
            self._complete_document_task(current_session, user_input, started_at)
            return current_session.messages[-1]

    monkeypatch.setattr(chat_router, "get_session_store", lambda: store)
    monkeypatch.setattr(chat_router, "get_agent", lambda: StubAgent())
    monkeypatch.setattr(
        chat_router,
        "get_task_service",
        lambda: (_ for _ in ()).throw(AssertionError("不应交给旧任务服务")),
    )

    response = asyncio.run(
        chat_router.confirm_session_task(
            session.id,
            "file-write-123",
            chat_router.ConfirmSessionTaskRequest(confirmed=confirmed, user_input=expected_text),
        )
    )

    assert calls == [expected_text]
    assert response["message"]["metadata"]["task_event"]["status"] == expected_status


def test_task_feedback_is_persisted_and_available_with_quality(tmp_path, monkeypatch):
    store = SessionStore(storage_dir=tmp_path / "sessions")
    quality_store = TaskQualityStore(database_path=tmp_path / "quality.db")
    session = store.create(Session(title="test", model="m"))
    session.messages.append(
        Message(
            role="assistant",
            content="已完成",
            metadata={
                "task_event": {
                    "task_id": "task-quality-1",
                    "status": "done",
                    "result": {
                        "success": True,
                        "verification": {
                            "passed": True,
                            "checks": [{"name": "document_quality", "passed": True}],
                        },
                    },
                }
            },
        )
    )
    store.save(session)
    monkeypatch.setattr(chat_router, "get_session_store", lambda: store)
    monkeypatch.setattr(chat_router, "get_task_quality_store", lambda: quality_store)

    feedback = asyncio.run(
        chat_router.submit_task_feedback(
            session.id,
            "task-quality-1",
            chat_router.TaskFeedbackRequest(category="formatting", comment="封面标题太长"),
        )
    )
    quality = asyncio.run(chat_router.get_task_quality(session.id, "task-quality-1"))

    assert feedback["category"] == "formatting"
    assert quality["verification_passed"] is True
    assert quality["feedback"][0]["comment"] == "封面标题太长"


def test_send_message_stream_confirms_pending_chat_file_write_without_office_fallback(
    tmp_path, monkeypatch
):
    """输入框里的“确认”也必须恢复原始待写入工具调用。"""
    store = SessionStore(storage_dir=tmp_path / "sessions")
    session = store.create(Session(title="test", model="m"))
    session.messages.append(
        Message(
            role="assistant",
            content="内容已准备好，等待确认。",
            metadata={
                "document_task": {
                    "tool_calls": [
                        {
                            "id": "write-1",
                            "name": "create_presentation_from_outline",
                            "arguments": {"title": "AI"},
                        }
                    ]
                },
                "task_event": {
                    "task_id": "file-write-123",
                    "status": "awaiting_confirm",
                    "task_type": "文件写入",
                    "confirmation_request": {"kind": "plan_review"},
                },
            },
        )
    )
    store.update(session.id)

    class StubAgent:
        def _complete_document_task(self, current_session, user_input, _started_at):
            assert user_input == "确认"
            current_session.messages.append(Message(role="user", content=user_input))
            current_session.messages.append(
                Message(
                    role="assistant",
                    content="已完成文件写入",
                    metadata={
                        "task_event": {
                            "task_id": "file-write-123",
                            "status": "done",
                            "task_type": "文件写入",
                        }
                    },
                )
            )
            current_session.status = SessionStatus.IDLE
            return "已完成文件写入", []

        def complete_document_task(
            self, current_session, pending_message, started_at, *, confirmed, user_input
        ):
            self._complete_document_task(current_session, user_input, started_at)
            return current_session.messages[-1]

        def stream_document_task(
            self, current_session, pending_message, started_at, *, confirmed, user_input
        ):
            self._complete_document_task(current_session, user_input, started_at)
            yield "已完成文件写入"
            yield "\0DONE\0"

        def stream_complete_pending_office_task(self, *_args):
            raise AssertionError("普通待写入任务不应走 Office fallback")

    monkeypatch.setattr(chat_router, "get_session_store", lambda: store)
    monkeypatch.setattr(chat_router, "get_agent", lambda: StubAgent())

    response = asyncio.run(
        chat_router.send_message_stream(
            session.id,
            chat_router.SendMessageRequest(content="确认"),
        )
    )
    chunks = []
    while True:
        try:
            chunks.append(asyncio.run(response.body_iterator.__anext__()))
        except StopAsyncIteration:
            break

    body = "".join(chunks)
    assert "已完成文件写入" in body
    assert "office_docx_" not in body


def test_find_pending_task_message_prefers_exact_task_id():
    session = Session(title="test", model="m")
    session.messages.extend(
        [
            Message(
                role="assistant",
                content="第一个任务",
                metadata={"task_event": {"task_id": "task-1", "status": "awaiting_confirm"}},
            ),
            Message(
                role="assistant",
                content="第二个任务",
                metadata={"task_event": {"task_id": "task-2", "status": "awaiting_confirm"}},
            ),
        ]
    )

    matched = chat_router._find_pending_task_message(session, task_id="task-1")

    assert matched is not None
    assert matched.metadata["task_event"]["task_id"] == "task-1"


def test_live_task_event_preserves_pending_ppt_output_metadata():
    event = chat_router._build_live_task_event(
        task_id="ppt-task",
        status="analyzing",
        task_type="资料增强型PPT需求确认",
        message="正在根据补充重新分析",
        previous_task={
            "artifact_kind": "pptx",
            "output_target": {"title": "A股市场分析", "output_format": "pptx"},
            "input_sources": [{"kind": "user_request", "label": "用户需求"}],
        },
    )

    assert event["artifact_kind"] == "pptx"
    assert event["output_target"]["output_format"] == "pptx"
    assert event["output_target"]["title"] == "A股市场分析"


def test_send_message_stream_direct_office_without_topic_does_not_emit_fake_task(
    tmp_path,
    monkeypatch,
):
    store = SessionStore(storage_dir=tmp_path / "sessions")
    session = store.create(Session(title="test", model="m"))
    store.update(session.id)

    class StubAgent:
        def _resolve_direct_document_request(self, _session, _content):
            return None, None

    monkeypatch.setattr(chat_router, "get_session_store", lambda: store)
    monkeypatch.setattr(chat_router, "get_agent", lambda: StubAgent())

    response = asyncio.run(
        chat_router.send_message_stream(
            session.id,
            chat_router.SendMessageRequest(content="帮我生成一个 PPT"),
        )
    )

    chunks = []
    while True:
        try:
            chunks.append(asyncio.run(response.body_iterator.__anext__()))
        except StopAsyncIteration:
            break

    body = "".join(chunks)
    assert "task_event" not in body
    assert "我还没拿到足够信息来生成文件，请补充主题。" in body


def test_confirm_session_task_stream_handles_uploaded_document_task_without_office_fallback(
    tmp_path,
    monkeypatch,
):
    store = SessionStore(storage_dir=tmp_path / "sessions")
    session = store.create(Session(title="test", model="m"))
    session.messages.append(
        Message(
            role="assistant",
            content="文档任务候选计划，等待确认。",
            metadata={
                "task_event": {
                    "task_id": "upload-task-123",
                    "status": "awaiting_confirm",
                    "task_type": "word_write",
                    "runtime_mode": "document",
                    "task_snapshot": {"task": {"task_id": "upload-task-123"}},
                    "confirmation_request": {"kind": "plan_review"},
                },
            },
        )
    )
    store.update(session.id)

    class StubService:
        def confirm_and_execute(self, task_id, confirmed, user_input=None, task_snapshot=None):
            assert task_id == "upload-task-123"
            assert confirmed is True
            assert task_snapshot == {"task": {"task_id": "upload-task-123"}}
            return {
                "task_id": task_id,
                "status": "done",
                "task_type": "word_write",
                "runtime_mode": "document",
                "execution_path": "document_from_context",
                "artifact_kind": "document",
                "task_snapshot": {"task": {"task_id": task_id, "status": "done"}},
                "result": {"success": True},
            }

    class StubAgent:
        def stream_complete_pending_office_task(self, *_args):
            raise AssertionError("上传文档任务不应走 Office fallback")

        def reject_pending_office_task(self, *_args):
            raise AssertionError("上传文档任务不应走 Office fallback")

    monkeypatch.setattr(chat_router, "get_session_store", lambda: store)
    monkeypatch.setattr(chat_router, "get_task_service", lambda: StubService())
    monkeypatch.setattr(chat_router, "get_agent", lambda: StubAgent())

    response = asyncio.run(
        chat_router.confirm_session_task_stream(
            session.id,
            "upload-task-123",
            chat_router.ConfirmSessionTaskRequest(confirmed=True, user_input="确认"),
        )
    )

    chunks = []
    while True:
        try:
            chunks.append(asyncio.run(response.body_iterator.__anext__()))
        except StopAsyncIteration:
            break

    body = "".join(chunks)
    assert "upload-task-123" in body
    assert "done" in body


def test_maybe_handle_task_message_routes_office_clarification_followup(monkeypatch):
    session = Session(title="test", model="m")
    session.messages.append(
        Message(
            role="assistant",
            content="收到，你说当前版本《ai发展》有问题。具体要改哪些？",
            metadata={
                "task_event": {
                    "task_id": "office_ppt_ai发展_clarify",
                    "status": "awaiting_confirm",
                    "task_type": "资料增强型PPT需求确认",
                    "confirmation_request": {
                        "kind": "ambiguity_resolution",
                    },
                },
                "document_task": {
                    "doc_kind": "ppt",
                    "topic": "ai发展",
                    "focus": "overview",
                    "original_user_input": "当前的ai发展.pptx生成出来的有问题，帮我重新生成一版",
                },
            },
        )
    )

    class StubAgent:
        def resume_pending_office_clarification(
            self, session, pending_message, user_input, response_started_at
        ):
            assert user_input == "把第4页换成具体数据"
            return Message(
                role="assistant",
                content="我已经整理好《ai发展》的PPT计划。你确认后，我再正式创建文件并写入内容。",
                metadata={
                    "task_event": {
                        "task_id": "office_ppt_ai发展",
                        "status": "awaiting_confirm",
                    }
                },
            )

    monkeypatch.setattr(chat_router, "get_agent", lambda: StubAgent())

    message = chat_router._maybe_handle_task_message(
        session,
        "把第4页换成具体数据",
        [],
        [],
    )

    assert message is not None
    assert message.content.startswith("我已经整理好")
    assert session.messages[-2].role == "user"
    assert session.messages[-2].content == "把第4页换成具体数据"
    assert session.messages[-1].role == "assistant"


def test_clarification_followup_streams_analyzing_before_replanning(tmp_path, monkeypatch):
    store = SessionStore(storage_dir=tmp_path / "sessions")
    session = store.create(Session(title="test", model="m"))
    session.messages.append(
        Message(
            role="assistant",
            content="请补充时间范围。",
            metadata={
                "task_event": {
                    "task_id": "clarify-1",
                    "status": "awaiting_confirm",
                    "task_type": "PPT 需求确认",
                    "plan_display": "等待范围确认",
                    "confirmation_request": {"kind": "ambiguity_resolution"},
                },
                "document_task": {
                    "orchestrator_task_id": "clarify-1",
                    "doc_kind": "ppt",
                    "topic": "A股市场分析",
                    "focus": "research",
                    "original_user_input": "做一份 A股市场分析 PPT",
                },
            },
        )
    )
    store.update(session.id)

    class StubAgent:
        def stream_resume_pending_office_clarification(self, *_args):
            event = {"task_id": "clarify-1", "status": "awaiting_confirm", "steps": []}
            yield f"\0TASK_EVENT:{json.dumps(event)}\0"
            yield "已重新生成计划。"
            yield "\0DONE\0"

    monkeypatch.setattr(chat_router, "get_session_store", lambda: store)
    monkeypatch.setattr(chat_router, "get_agent", lambda: StubAgent())

    response = asyncio.run(
        chat_router.send_message_stream(
            session.id,
            chat_router.SendMessageRequest(content="做 2026 年截至目前的数据版"),
        )
    )
    chunks = []
    while True:
        try:
            chunks.append(asyncio.run(response.body_iterator.__anext__()))
        except StopAsyncIteration:
            break

    task_events = [
        json.loads(line[6:])["payload"]
        for chunk in chunks
        for line in chunk.splitlines()
        if line.startswith("data: ") and json.loads(line[6:]).get("type") == "task_event"
    ]
    assert [event["status"] for event in task_events] == ["analyzing", "awaiting_confirm"]
    assert task_events[0]["steps"][1]["status"] == "active"


def test_maybe_handle_task_message_can_reject_office_clarification():
    session = Session(title="test", model="m")
    session.messages.append(
        Message(
            role="assistant",
            content="收到，你说当前版本《ai发展》有问题。具体要改哪些？",
            metadata={
                "task_event": {
                    "task_id": "office_ppt_ai发展_clarify",
                    "status": "awaiting_confirm",
                    "task_type": "资料增强型PPT需求确认",
                    "confirmation_request": {
                        "kind": "ambiguity_resolution",
                    },
                },
                "document_task": {
                    "doc_kind": "ppt",
                    "topic": "ai发展",
                    "focus": "overview",
                    "original_user_input": "当前的ai发展.pptx生成出来的有问题，帮我重新生成一版",
                },
            },
        )
    )

    message = chat_router._maybe_handle_task_message(
        session,
        "取消",
        [],
        [],
    )

    assert message is not None
    assert message.metadata["task_event"]["status"] == "rejected"
    assert "停止" in message.content


def test_send_message_route_is_gone():
    with pytest.raises(chat_router.HTTPException) as exc_info:
        asyncio.run(
            chat_router.send_message(
                "session-1",
                chat_router.SendMessageRequest(content="你好"),
            )
        )

    assert exc_info.value.status_code == 410


def test_session_detail_includes_structured_tasks(monkeypatch):
    session = Session(title="test", model="m")
    session.messages.extend(
        [
            Message(
                role="assistant",
                content="文档任务候选计划，等待确认。",
                metadata={
                    "task_event": {
                        "task_id": "office_docx_ai-agent",
                        "status": "awaiting_confirm",
                        "task_type": "资料增强型Word 报告",
                        "runtime_mode": "document",
                        "confirmation_request": {
                            "kind": "plan_review",
                        },
                    }
                },
            ),
            Message(
                role="assistant",
                content="已为你生成《AI Agent 行业》资料增强型 Word 报告。",
                metadata={
                    "task_event": {
                        "task_id": "office_docx_ai-agent",
                        "status": "done",
                        "task_type": "资料增强型Word 报告",
                        "runtime_mode": "document",
                        "execution_path": "research_then_document",
                        "result": {"success": True},
                    },
                    "output_files": [
                        {
                            "title": "AI Agent 行业",
                            "file_path": "/tmp/ai-agent.docx",
                            "output_format": "docx",
                        }
                    ],
                },
            ),
            Message(
                role="assistant",
                content="当前仍需补充方向。",
                metadata={
                    "task_event": {
                        "task_id": "office_docx_ai-agent_clarify",
                        "status": "awaiting_confirm",
                        "task_type": "资料增强型Word 报告需求确认",
                        "runtime_mode": "document",
                        "confirmation_request": {
                            "kind": "ambiguity_resolution",
                        },
                    }
                },
            ),
        ]
    )

    class StubDocumentStore:
        def list_by_session(self, session_id: str):
            assert session_id == session.id
            return []

    monkeypatch.setattr(chat_router, "get_document_store", lambda: StubDocumentStore())

    detail = chat_router._session_detail(session)

    assert len(detail["tasks"]) == 1
    assert detail["tasks"][0]["task_id"] == "office_docx_ai-agent"
    assert detail["tasks"][0]["result"]["output_files"][0]["output_format"] == "docx"


def test_send_message_stream_persists_user_turn_before_first_chunk(tmp_path, monkeypatch):
    storage_dir = tmp_path / "sessions"
    store = SessionStore(storage_dir=storage_dir)
    session = store.create(Session(title="test", model="m"))

    class StubAgent:
        def chat_stream(self, session, user_input, file_context="", file_ids=None, file_info=None):
            session.messages.append(Message(role="user", content=user_input))
            session.status = SessionStatus.THINKING
            session.touch()

            def _run():
                yield "第一段"

            return _run()

    monkeypatch.setattr(chat_router, "get_session_store", lambda: store)
    monkeypatch.setattr(chat_router, "get_agent", lambda: StubAgent())

    response = asyncio.run(
        chat_router.send_message_stream(
            session.id,
            chat_router.SendMessageRequest(content="你好"),
        )
    )

    first_chunk = asyncio.run(response.body_iterator.__anext__())
    persisted = json.loads((storage_dir / f"{session.id}.json").read_text(encoding="utf-8"))

    assert "第一段" in first_chunk
    assert persisted["messages"][-1]["content"] == "你好"


def test_send_message_stream_routes_direct_ppt_to_office_plan(tmp_path, monkeypatch):
    storage_dir = tmp_path / "sessions"
    store = SessionStore(storage_dir=storage_dir)
    session = store.create(Session(title="新会话", model="m"))
    calls = []

    class StubAgent:
        def _resolve_direct_document_request(self, current_session, user_input):
            calls.append(("resolve", user_input, current_session.messages[-1].content))
            return "ppt", {
                "topic": "ai对各个行业的影响",
                "focus": "overview",
                "plan_display": "PPT 大纲：\n  1. 行业影响",
                "compose_payload": {
                    "title": "ai对各个行业的影响",
                    "subtitle": "基于公开资料整理",
                    "slides": [{"title": "行业影响", "body": "AI 正在影响多个行业。"}],
                },
                "stage_timings_ms": {"retrieval": 1, "synthesis": 1},
                "research_summary": {
                    "query_count": 1,
                    "source_count": 1,
                    "queries": ["AI 行业影响"],
                },
            }

        def _apply_direct_document_payload(
            self,
            current_session,
            *,
            doc_kind,
            payload,
            user_input,
            response_started_at,
        ):
            calls.append(("apply", doc_kind, payload["topic"], user_input))
            current_session.messages.append(
                Message(
                    role="assistant",
                    content="我已经整理好 PPT 计划。你确认后，我再正式创建文件并写入内容。",
                    metadata={
                        "task_event": {
                            "task_id": "office_ppt_ai",
                            "status": "awaiting_confirm",
                            "task_type": "资料增强型PPT",
                            "confirmation_request": {"kind": "plan_review"},
                        }
                    },
                )
            )
            current_session.status = SessionStatus.AWAITING_CONFIRMATION
            return current_session.messages[-1].content

        def chat_stream(self, *args, **kwargs):
            raise AssertionError("direct PPT requests must not fall back to generic chat_stream")

    monkeypatch.setattr(chat_router, "get_session_store", lambda: store)
    monkeypatch.setattr(chat_router, "get_agent", lambda: StubAgent())

    response = asyncio.run(
        chat_router.send_message_stream(
            session.id,
            chat_router.SendMessageRequest(content="帮我生成一份 “ai对各个行业的影响” ppt"),
        )
    )

    chunks = []
    while True:
        try:
            chunks.append(asyncio.run(response.body_iterator.__anext__()))
        except StopAsyncIteration:
            break

    body = "".join(chunks)
    assert calls[0][0] == "resolve"
    assert calls[1][0] == "apply"
    assert "awaiting_confirm" in body
    assert "我已经整理好 PPT 计划" in body


def test_confirm_session_task_stream_emits_executing_event(tmp_path, monkeypatch):
    """测试确认执行 SSE 流发出 executing 事件"""
    store = SessionStore(storage_dir=tmp_path / "sessions")
    session = store.create(Session(title="test", model="m"))
    session.messages.append(
        Message(
            role="assistant",
            content="等待确认",
            metadata={
                "document_task": {"doc_kind": "ppt", "topic": "test", "compose_payload": {}},
                "task_event": {
                    "task_id": "task-123",
                    "status": "awaiting_confirm",
                    "task_type": "PPT",
                },
            },
        )
    )
    store.update(session.id)

    class StubAgent:
        def stream_complete_pending_office_task(self, session, pending_message, started_at):
            yield '\0TASK_EVENT:{"task_id":"task-123","status":"executing","message":"执行中..."}\0'
            yield '\0TASK_EVENT:{"task_id":"task-123","status":"done","message":"完成"}\0'
            yield "\0DONE\0"

        def stream_document_task(
            self, session, pending_message, started_at, *, confirmed, user_input
        ):
            yield from self.stream_complete_pending_office_task(
                session, pending_message, started_at
            )

        def reject_pending_office_task(self, pending_message, started_at):
            return Message(
                role="assistant",
                content="已取消",
                metadata={"task_event": {"task_id": "task-123", "status": "rejected"}},
            )

    monkeypatch.setattr(chat_router, "get_session_store", lambda: store)
    monkeypatch.setattr(chat_router, "get_agent", lambda: StubAgent())

    response = asyncio.run(
        chat_router.confirm_session_task_stream(
            session.id,
            "task-123",
            chat_router.ConfirmSessionTaskRequest(confirmed=True),
        )
    )

    chunks = []
    while True:
        try:
            chunks.append(asyncio.run(response.body_iterator.__anext__()))
        except StopAsyncIteration:
            break

    body = "".join(chunks)
    assert "executing" in body
    assert "done" in body


def test_confirm_session_task_stream_can_reject(tmp_path, monkeypatch):
    """测试确认执行 SSE 流可以拒绝任务"""
    store = SessionStore(storage_dir=tmp_path / "sessions")
    session = store.create(Session(title="test", model="m"))
    session.messages.append(
        Message(
            role="assistant",
            content="等待确认",
            metadata={
                "document_task": {"doc_kind": "ppt", "topic": "test", "compose_payload": {}},
                "task_event": {
                    "task_id": "task-123",
                    "status": "awaiting_confirm",
                    "task_type": "PPT",
                },
            },
        )
    )
    store.update(session.id)

    class StubAgent:
        def stream_complete_pending_office_task(self, session, pending_message, started_at):
            yield '\0TASK_EVENT:{"task_id":"task-123","status":"executing"}\0'
            yield "\0DONE\0"

        def stream_document_task(
            self, session, pending_message, started_at, *, confirmed, user_input
        ):
            if confirmed:
                yield from self.stream_complete_pending_office_task(
                    session, pending_message, started_at
                )
            else:
                message = self.reject_pending_office_task(pending_message, started_at)
                yield f"\0TASK_EVENT:{json.dumps(message.metadata['task_event'])}\0"
                yield message.content
                yield "\0DONE\0"

        def reject_pending_office_task(self, pending_message, started_at):
            return Message(
                role="assistant",
                content="已取消，不会创建文件。",
                metadata={"task_event": {"task_id": "task-123", "status": "rejected"}},
            )

    monkeypatch.setattr(chat_router, "get_session_store", lambda: store)
    monkeypatch.setattr(chat_router, "get_agent", lambda: StubAgent())

    response = asyncio.run(
        chat_router.confirm_session_task_stream(
            session.id,
            "task-123",
            chat_router.ConfirmSessionTaskRequest(confirmed=False),
        )
    )

    chunks = []
    while True:
        try:
            chunks.append(asyncio.run(response.body_iterator.__anext__()))
        except StopAsyncIteration:
            break

    body = "".join(chunks)
    assert "rejected" in body
    assert "已取消" in body


def test_get_task_status_returns_active_task(tmp_path, monkeypatch):
    """测试任务状态轮询接口返回活跃任务状态"""
    from apps.api.app.services.session_task_view import clear_active_task, update_active_task

    store = SessionStore(storage_dir=tmp_path / "sessions")
    session = store.create(Session(title="test", model="m"))
    store.update(session.id)

    # 更新活跃任务状态
    update_active_task(
        "task-123",
        {
            "task_id": "task-123",
            "status": "executing",
            "progress_percent": 50,
            "current_tool": "create_pptx",
        },
    )

    monkeypatch.setattr(chat_router, "get_session_store", lambda: store)

    # 查询任务状态
    result = asyncio.run(chat_router.get_task_status(session.id, "task-123"))

    assert result["task_id"] == "task-123"
    assert result["status"] == "executing"
    assert result["progress_percent"] == 50

    # 清理
    clear_active_task("task-123")


def test_get_task_status_falls_back_to_message_history(tmp_path, monkeypatch):
    """测试任务状态轮询接口回退到消息历史"""
    store = SessionStore(storage_dir=tmp_path / "sessions")
    session = store.create(Session(title="test", model="m"))
    session.messages.append(
        Message(
            role="assistant",
            content="已完成",
            metadata={
                "task_event": {
                    "task_id": "task-456",
                    "status": "done",
                    "message": "任务完成",
                },
            },
        )
    )
    store.update(session.id)

    monkeypatch.setattr(chat_router, "get_session_store", lambda: store)

    # 查询任务状态
    result = asyncio.run(chat_router.get_task_status(session.id, "task-456"))

    assert result["task_id"] == "task-456"
    assert result["status"] == "done"


def test_get_task_status_returns_404_for_missing_task(tmp_path, monkeypatch):
    """测试任务状态轮询接口对不存在的任务返回 404"""
    store = SessionStore(storage_dir=tmp_path / "sessions")
    session = store.create(Session(title="test", model="m"))
    store.update(session.id)

    monkeypatch.setattr(chat_router, "get_session_store", lambda: store)

    # 查询不存在的任务状态
    with pytest.raises(chat_router.HTTPException) as exc_info:
        asyncio.run(chat_router.get_task_status(session.id, "nonexistent-task"))

    assert exc_info.value.status_code == 404
