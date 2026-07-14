import json

from apps.api.app.services.session_task_view import build_session_tasks
from packages.agent_core import conversation as conversation_module
from packages.agent_core.conversation import ConversationAgent
from packages.agent_core.office_task_runner import OfficeTaskRunner
from packages.schemas.conversation import Session, ToolCallInfo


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


def test_office_task_runner_persists_one_document_job_across_confirmation():
    runner = OfficeTaskRunner(_Owner())
    pending = runner.create_office_pending_message(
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

    pending_job = pending.metadata["document_job"]
    assert pending_job["status"] == "awaiting_confirmation"
    assert pending.metadata["task_event"]["task_id"] == pending_job["job_id"]

    completed = runner.complete_pending_office_task(Session(), pending, 0.0)
    completed_job = completed.metadata["document_job"]

    assert completed_job["job_id"] == pending_job["job_id"]
    assert completed_job["status"] == "completed"
    assert completed_job["artifacts"] == [
        {
            "title": "ai-impact",
            "file_path": "/tmp/ai-impact.pptx",
            "output_format": "pptx",
            "content_id": "content-123",
        }
    ]
    assert completed.metadata["task_event"]["task_id"] == pending_job["job_id"]


def test_office_task_stream_uses_the_same_job_id_while_generating():
    runner = OfficeTaskRunner(_Owner())
    pending = runner.create_office_pending_message(
        doc_kind="docx",
        topic="AI 行业影响",
        focus="overview",
        user_input="生成 AI 行业影响 Word 文档",
        plan_display="报告大纲",
        compose_payload={"template_id": "business_report_docx", "data": {}},
        stage_timings_ms={},
        research_summary={},
        response_started_at=0.0,
    )

    chunks = list(runner.stream_complete_pending_office_task(Session(), pending, 0.0))
    task_events = [
        json.loads(chunk.removeprefix("\0TASK_EVENT:").removesuffix("\0"))
        for chunk in chunks
        if chunk.startswith("\0TASK_EVENT:")
    ]

    assert len(task_events) == 2
    assert {event["task_id"] for event in task_events} == {
        pending.metadata["document_job"]["job_id"]
    }


def test_direct_file_write_confirmation_uses_the_same_document_job(monkeypatch):
    agent = ConversationAgent.__new__(ConversationAgent)
    session = Session()
    tool_call = ToolCallInfo(
        id="call-1",
        name="render_document_template",
        arguments={
            "template_id": "business_report_docx",
            "data": {"title": "AI 行业影响"},
        },
    )
    monkeypatch.setattr(
        conversation_module,
        "get_tool_func",
        lambda _name: lambda **_kwargs: {
            "file_path": "/tmp/ai-impact.docx",
            "title": "AI 行业影响",
            "format": "docx",
        },
    )

    agent._request_file_write_confirmation(session, [tool_call], 0.0)
    pending = session.messages[-1]
    pending_job = pending.metadata["document_job"]

    reply, _results = agent._complete_pending_file_write(session, "确认", 0.0)
    completed = session.messages[-1].metadata["document_job"]

    assert reply.startswith("文件已生成")
    assert completed["job_id"] == pending_job["job_id"]
    assert completed["status"] == "completed"
    assert completed["artifacts"][0]["output_format"] == "docx"


def test_pending_direct_file_write_does_not_create_a_second_sidebar_task():
    agent = ConversationAgent.__new__(ConversationAgent)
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
    assert tasks[0]["task_id"] == session.messages[-1].metadata["document_job"]["job_id"]
