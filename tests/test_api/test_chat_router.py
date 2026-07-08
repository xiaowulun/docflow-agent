import asyncio
import json

import pytest

from apps.api.app.routers import chat as chat_router
from apps.api.app.services.session_store import SessionStore
from packages.schemas.conversation import Message, Session, SessionStatus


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
                "office_clarification_payload": {
                    "doc_kind": "ppt",
                    "topic": "ai发展",
                    "focus": "overview",
                    "original_user_input": "当前的ai发展.pptx生成出来的有问题，帮我重新生成一版",
                },
            },
        )
    )

    class StubAgent:
        def resume_pending_office_clarification(self, session, pending_message, user_input, response_started_at):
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
                "office_clarification_payload": {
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
