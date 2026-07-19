"""Public SSE envelope contracts for chat and document task streams."""

import pytest
from pydantic import ValidationError

from packages.schemas.sse import SSEEvent, SSEEventType, TaskEventPayload


def test_chat_sse_event_has_no_task_fields():
    event = SSEEvent.create(
        sequence=1,
        event_type=SSEEventType.TEXT,
        payload={"content": "你好"},
    )

    assert event.model_dump() == {
        "type": "text",
        "event_id": event.event_id,
        "sequence": 1,
        "payload": {"content": "你好"},
    }
    assert "task_id" not in event.payload


def test_task_event_requires_document_task_payload():
    payload = TaskEventPayload(
        task_id="task-1",
        status="awaiting_confirm",
        plan_version=2,
        execution_path="research_then_document",
        artifact_kind="pptx",
        steps=[],
        confirmation_request={"kind": "plan_review"},
        result={"verification": {"checks": []}, "output_files": []},
    )

    event = SSEEvent.create(sequence=2, event_type=SSEEventType.TASK_EVENT, payload=payload)

    assert event.payload["task_id"] == "task-1"
    assert event.payload["result"]["verification"]["checks"] == []


def test_task_event_rejects_payload_without_task_id():
    with pytest.raises(ValidationError, match="task_id"):
        SSEEvent.create(
            sequence=2,
            event_type=SSEEventType.TASK_EVENT,
            payload={"status": "awaiting_confirm"},
        )


def test_error_event_requires_diagnostic_detail():
    with pytest.raises(ValidationError, match="error_detail"):
        SSEEvent.create(
            sequence=3,
            event_type=SSEEventType.ERROR,
            payload={"error": "tool unavailable"},
        )


def test_session_sse_cursor_is_persisted_for_reconnect(monkeypatch):
    from apps.api.app.routers import chat as chat_router
    from packages.schemas.conversation import Session

    session = Session()
    monkeypatch.setattr(chat_router, "_persist_session", lambda _store, _session: None)

    first = chat_router._persisted_sse(object(), session, {"type": "text", "content": "a"})
    second = chat_router._sse({"type": "text", "content": "b"})

    assert '"sequence":1' in first
    assert '"sequence":2' in second
    assert session.sse_sequence == 2
    chat_router._persisted_sse(object(), session, {"type": "done"})
