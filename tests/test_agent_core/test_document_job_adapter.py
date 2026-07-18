import json

from apps.api.app.services.session_task_view import build_session_tasks
from packages.agent_core import conversation as conversation_module
from packages.agent_core.conversation import ConversationAgent
from packages.agent_core.office_task_runner import OfficeTaskRunner
from packages.agent_core.task_runtime import get_task_runtime_registry
from packages.schemas.conversation import Message, Session, ToolCallInfo
from packages.schemas.plan import Action


class _Owner:
    def _elapsed_ms(self, _started_at: float) -> int:
        return 1

    def _build_office_confirmation_request(self, *_args, **_kwargs) -> dict:
        return {"kind": "file_write", "options": ["approve", "reject"]}

    def _build_office_task_context(self, **_kwargs) -> dict:
        return {}

    def _format_stage_duration(self, duration: int) -> str:
        return f"{duration}ms"

    def _execute_logged_tool_batch(self, *_args, **_kwargs) -> list[dict]:
        return [
            {
                "file_path": "/tmp/ai-impact.pptx",
                "content_id": "content-123",
                "total_slides": 8,
            }
        ]

    def _yield_logged_tool_events(self, *_args, **_kwargs):
        return iter(())


def test_office_task_runner_requires_orchestrator_state_for_pending_messages():
    runner = OfficeTaskRunner(_Owner())
    try:
        runner.create_office_pending_message(
            doc_kind="ppt",
            topic="AI 行业影响",
            focus="research",
            user_input="生成 AI 行业影响 PPT",
            plan_display="8 页汇报大纲",
            compose_payload={"title": "AI 行业影响", "slides": [{"title": "概览"}]},
            stage_timings_ms={"retrieval": 10, "synthesis": 20},
            research_summary={"source_count": 3},
            response_started_at=0.0,
        )
    except ValueError as exc:
        assert "orchestrator task state" in str(exc)
    else:
        raise AssertionError("expected create_office_pending_message to reject missing task state")


def test_office_task_stream_fails_closed_without_runtime_state():
    runner = OfficeTaskRunner(_Owner())
    pending = Message(
        role="assistant",
        content="等待确认",
        metadata={
            "office_task_payload": {
                "doc_kind": "docx",
                "topic": "AI 行业影响",
                "focus": "overview",
                "user_input": "生成 AI 行业影响 Word 文档",
                "compose_payload": {"template_id": "business_report_docx", "data": {}},
            }
        },
    )

    chunks = list(runner.stream_complete_pending_office_task(Session(), pending, 0.0))
    task_events = [
        json.loads(chunk.removeprefix("\0TASK_EVENT:").removesuffix("\0"))
        for chunk in chunks
        if chunk.startswith("\0TASK_EVENT:")
    ]

    assert len(task_events) == 1
    assert task_events[0]["status"] == "failed"
    assert "未执行文件写入" in task_events[0]["message"]


def test_direct_file_write_confirmation_uses_orchestrator_lifecycle(monkeypatch, tmp_path):
    get_task_runtime_registry().clear()
    agent = ConversationAgent.__new__(ConversationAgent)
    agent._document_orchestrators = {}
    session = Session()
    output_path = tmp_path / "ai-impact.docx"
    tool_call = ToolCallInfo(
        id="call-1",
        name="render_document_template",
        arguments={
            "template_id": "business_report_docx",
            "data": {"title": "AI 行业影响"},
        },
    )

    def write_file(**_kwargs):
        output_path.write_text("generated", encoding="utf-8")
        return {
            "file_path": str(output_path),
            "title": "AI 行业影响",
            "format": "docx",
        }

    monkeypatch.setattr(conversation_module, "get_tool_func", lambda _name: write_file)

    agent._request_file_write_confirmation(session, [tool_call], 0.0)
    pending = session.messages[-1]
    task_id = pending.metadata["pending_file_write"]["orchestrator_task_id"]

    reply, _results = agent._complete_pending_file_write(session, "确认", 0.0)

    assert reply.startswith("文件已生成")
    assert session.messages[-1].metadata["task_event"]["task_id"] == task_id
    assert agent._document_orchestrators[task_id].get_task(task_id).status.value == "done"


def test_pending_direct_file_write_does_not_create_a_second_sidebar_task():
    get_task_runtime_registry().clear()
    agent = ConversationAgent.__new__(ConversationAgent)
    agent._document_orchestrators = {}
    session = Session()
    agent._request_file_write_confirmation(
        session,
        [
            ToolCallInfo(
                id="call-1",
                name="create_presentation_from_outline",
                arguments={"title": "AI 行业影响", "slides": [{"title": "概览"}]},
            )
        ],
        0.0,
    )

    tasks = build_session_tasks(session)

    assert len(tasks) == 1
    assert (
        tasks[0]["task_id"]
        == session.messages[-1].metadata["pending_file_write"]["orchestrator_task_id"]
    )


def test_file_write_without_a_re_readable_path_fails_verification():
    result = ConversationAgent._verify_file_write_action(
        action=Action(
            tool_name="set_docx",
            action_type="write",
            description="更新文档",
        ),
        output={"success": True},
    )

    assert result["passed"] is False
    assert result["checks"][0]["passed"] is False


def test_direct_file_write_confirmation_can_restore_orchestrator_from_snapshot(
    monkeypatch,
    tmp_path,
):
    get_task_runtime_registry().clear()
    agent = ConversationAgent.__new__(ConversationAgent)
    agent._document_orchestrators = {}
    session = Session()
    output_path = tmp_path / "restored.docx"
    tool_call = ToolCallInfo(
        id="call-1",
        name="render_document_template",
        arguments={
            "template_id": "business_report_docx",
            "data": {"title": "恢复任务"},
        },
    )

    def write_file(**_kwargs):
        output_path.write_text("generated", encoding="utf-8")
        return {
            "file_path": str(output_path),
            "title": "恢复任务",
            "format": "docx",
        }

    monkeypatch.setattr(conversation_module, "get_tool_func", lambda _name: write_file)

    agent._request_file_write_confirmation(session, [tool_call], 0.0)
    task_id = session.messages[-1].metadata["pending_file_write"]["orchestrator_task_id"]

    # Simulate a process restart: runtime cache is gone, session metadata remains.
    get_task_runtime_registry().clear()
    restarted = ConversationAgent.__new__(ConversationAgent)
    restarted._document_orchestrators = {}

    reply, _results = restarted._complete_pending_file_write(session, "确认", 0.0)

    assert reply.startswith("文件已生成")
    assert session.messages[-1].metadata["task_event"]["task_id"] == task_id
    assert restarted._document_orchestrators[task_id].get_task(task_id).status.value == "done"
