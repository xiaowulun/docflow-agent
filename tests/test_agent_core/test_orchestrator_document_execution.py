from apps.api.app.services.task_quality_store import TaskQualityStore
from packages.agent_core import conversation as conversation_module
from packages.agent_core.conversation import ConversationAgent
from packages.agent_core.office_task_runner import OfficeTaskRunner
from packages.agent_core.orchestrator import Orchestrator
from packages.agent_core.task_runtime import get_task_runtime_registry
from packages.schemas.conversation import Message, Session
from packages.schemas.plan import Action
from packages.schemas.task import TaskStatus


def test_completed_office_event_marks_every_workflow_step_done():
    owner = type(
        "Owner",
        (),
        {"_build_office_task_context": lambda *_args, **_kwargs: {}},
    )()
    runner = OfficeTaskRunner(owner)

    event = runner.build_inflight_office_task_event(
        "docx",
        "市场报告",
        "overview",
        "done",
        "文档已生成并通过校验。",
    )

    assert event["status"] == "done"
    assert len(event["steps"]) == 5
    assert {step["status"] for step in event["steps"]} == {"done"}


def test_orchestrator_owns_planned_document_confirmation_execution_and_verification():
    orchestrator = Orchestrator()
    action = Action(
        tool_name="create_presentation_from_outline",
        action_type="write",
        description="生成 AI 行业影响 PPT",
        params={"title": "AI 行业影响"},
    )

    task = orchestrator.start_planned_document(
        user_input="生成 AI 行业影响 PPT",
        action=action,
        plan_display="PPT 大纲：\n  1. 行业影响",
        expected_output="AI 行业影响.pptx",
    )

    assert task.status == TaskStatus.AWAITING_CONFIRM
    assert task.confirmation_request is not None

    orchestrator.confirm(task.task_id)
    result = orchestrator.execute_document(
        task.task_id,
        execute_action=lambda received: {
            "file_path": "/tmp/ai-impact.pptx",
            "total_slides": 8,
            "tool_name": received.tool_name,
        },
        verify_action=lambda _action, output: {
            "passed": True,
            "checks": [
                {
                    "name": "generated_file",
                    "passed": bool(output["file_path"]),
                    "detail": output["file_path"],
                }
            ],
        },
    )

    finished = orchestrator.get_task(task.task_id)
    assert result["success"] is True
    assert finished is not None
    assert finished.status == TaskStatus.DONE
    assert finished.output_paths == ["/tmp/ai-impact.pptx"]
    assert result["execution_results"][0]["tool_name"] == "create_presentation_from_outline"


def test_orchestrator_marks_document_task_failed_when_verification_fails():
    orchestrator = Orchestrator()
    task = orchestrator.start_planned_document(
        user_input="生成报告",
        action=Action(
            tool_name="render_document_template",
            action_type="write",
            description="生成报告",
            params={},
        ),
        plan_display="报告大纲",
    )

    orchestrator.confirm(task.task_id)
    result = orchestrator.execute_document(
        task.task_id,
        execute_action=lambda _action: {"file_path": "/tmp/report.docx"},
        verify_action=lambda _action, _output: {
            "passed": False,
            "checks": [{"name": "officecli_validation", "passed": False, "detail": "invalid"}],
        },
    )

    finished = orchestrator.get_task(task.task_id)
    assert result["success"] is False
    assert finished is not None
    assert finished.status == TaskStatus.FAILED


def test_orchestrator_marks_document_task_failed_when_verifier_raises():
    orchestrator = Orchestrator()
    task = orchestrator.start_planned_document(
        user_input="生成报告",
        action=Action(
            tool_name="render_document_template",
            action_type="write",
            description="生成报告",
        ),
        plan_display="报告大纲",
    )

    orchestrator.confirm(task.task_id)
    result = orchestrator.execute_document(
        task.task_id,
        execute_action=lambda _action: {"file_path": "/tmp/report.docx"},
        verify_action=lambda _action, _output: (_ for _ in ()).throw(RuntimeError("boom")),
    )

    finished = orchestrator.get_task(task.task_id)
    assert result["success"] is False
    assert finished is not None
    assert finished.status == TaskStatus.FAILED


def test_orchestrator_verifies_completed_actions_before_a_later_action_fails():
    orchestrator = Orchestrator()
    task = orchestrator.start_planned_document(
        user_input="先生成再处理报告",
        action=[
            Action(
                tool_name="create_docx",
                action_type="write",
                description="生成报告",
            ),
            Action(
                tool_name="set_docx",
                action_type="write",
                description="更新报告",
            ),
        ],
        plan_display="生成并更新报告",
    )
    verified_actions = []

    orchestrator.confirm(task.task_id)
    result = orchestrator.execute_document(
        task.task_id,
        execute_action=lambda action: (
            {"file_path": "/tmp/report.docx"}
            if action.tool_name == "create_docx"
            else {"error": "更新失败"}
        ),
        verify_action=lambda action, _output: (
            verified_actions.append(action.tool_name)
            or {"passed": True, "checks": [{"name": "exists", "passed": True}]}
        ),
    )

    finished = orchestrator.get_task(task.task_id)
    assert result["success"] is False
    assert result["error"] == "更新失败"
    assert result["verification"]["passed"] is True
    assert verified_actions == ["create_docx"]
    assert finished is not None
    assert finished.status == TaskStatus.FAILED
    assert finished.output_paths == ["/tmp/report.docx"]


def test_orchestrator_does_not_mark_verification_passed_when_first_action_fails():
    orchestrator = Orchestrator()
    task = orchestrator.start_planned_document(
        user_input="生成报告",
        action=Action(
            tool_name="create_docx",
            action_type="write",
            description="生成报告",
        ),
        plan_display="生成报告",
    )

    orchestrator.confirm(task.task_id)
    result = orchestrator.execute_document(
        task.task_id,
        execute_action=lambda _action: {"error": "生成失败"},
        verify_action=lambda _action, _output: {"passed": True, "checks": []},
    )

    assert result["success"] is False
    assert result["verification"]["passed"] is False


def test_conversation_office_plan_uses_orchestrator_as_its_only_lifecycle_owner(monkeypatch):
    get_task_runtime_registry().clear()
    agent = ConversationAgent.__new__(ConversationAgent)
    agent._office_runner = OfficeTaskRunner(agent)
    agent._document_orchestrators = {}
    monkeypatch.setattr(agent, "_elapsed_ms", lambda _started: 1)
    monkeypatch.setattr(
        agent,
        "_execute_logged_tool_batch",
        lambda *_args: [{"file_path": "/tmp/ai-impact.pptx", "total_slides": 3}],
    )
    monkeypatch.setattr(
        agent,
        "_verify_document",
        lambda *_args: {"passed": True, "checks": [{"name": "officecli", "passed": True}]},
    )

    pending = agent._create_office_pending_message(
        doc_kind="ppt",
        topic="AI 行业影响",
        focus="overview",
        user_input="生成 AI 行业影响 PPT",
        plan_display="PPT 大纲",
        compose_payload={"title": "AI 行业影响", "slides": [{"title": "概览"}]},
        stage_timings_ms={},
        research_summary={},
        response_started_at=0.0,
    )

    task_id = pending.metadata["office_task_payload"]["orchestrator_task_id"]
    assert "document_job" not in pending.metadata
    assert (
        pending.metadata["task_event"]["task_snapshot"]
        == pending.metadata["office_task_payload"]["task_snapshot"]
    )
    task = agent._document_orchestrators[task_id].get_task(task_id)
    assert task is not None
    assert task.status == TaskStatus.AWAITING_CONFIRM

    completed = agent.complete_pending_office_task(Session(), pending, 0.0)

    assert completed.metadata["task_event"]["task_id"] == task_id
    assert agent._document_orchestrators[task_id].get_task(task_id).status == TaskStatus.DONE


def test_orchestrated_pending_message_fails_closed_without_runtime_state(monkeypatch):
    get_task_runtime_registry().clear()
    agent = ConversationAgent.__new__(ConversationAgent)
    agent._office_runner = OfficeTaskRunner(agent)
    agent._document_orchestrators = {}
    monkeypatch.setattr(agent, "_elapsed_ms", lambda _started: 1)
    pending = Message(
        role="assistant",
        content="等待确认",
        metadata={
            "office_task_payload": {
                "orchestrator_task_id": "task-after-restart",
                "doc_kind": "ppt",
            }
        },
    )

    result = agent.complete_pending_office_task(Session(), pending, 0.0)

    assert result.metadata["task_event"]["status"] == "failed"
    assert "未执行文件写入" in result.metadata["task_event"]["message"]


def test_orchestrated_office_task_can_restore_from_sqlite_snapshot(monkeypatch, tmp_path):
    get_task_runtime_registry().clear()
    agent = ConversationAgent.__new__(ConversationAgent)
    agent._office_runner = OfficeTaskRunner(agent)
    agent._document_orchestrators = {}
    monkeypatch.setattr(agent, "_elapsed_ms", lambda _started: 1)
    monkeypatch.setattr(
        agent,
        "_execute_logged_tool_batch",
        lambda *_args: [{"file_path": "/tmp/restored.pptx", "total_slides": 3}],
    )
    monkeypatch.setattr(
        agent,
        "_verify_document",
        lambda *_args: {"passed": True, "checks": [{"name": "officecli", "passed": True}]},
    )

    pending = agent._create_office_pending_message(
        doc_kind="ppt",
        topic="恢复任务",
        focus="overview",
        user_input="生成恢复任务 PPT",
        plan_display="PPT 大纲",
        compose_payload={"title": "恢复任务", "slides": [{"title": "概览"}]},
        stage_timings_ms={},
        research_summary={},
        response_started_at=0.0,
    )
    task_id = pending.metadata["office_task_payload"]["orchestrator_task_id"]
    quality_store = TaskQualityStore(database_path=tmp_path / "task-quality.db")
    quality_store.upsert_task_event(pending.metadata["task_event"], session_id="session-1")
    pending.metadata["office_task_payload"].pop("task_snapshot")
    monkeypatch.setattr(conversation_module, "get_task_quality_store", lambda: quality_store)

    get_task_runtime_registry().clear()
    restarted = ConversationAgent.__new__(ConversationAgent)
    restarted._office_runner = OfficeTaskRunner(restarted)
    restarted._document_orchestrators = {}
    monkeypatch.setattr(restarted, "_elapsed_ms", lambda _started: 1)
    monkeypatch.setattr(
        restarted,
        "_execute_logged_tool_batch",
        lambda *_args: [{"file_path": "/tmp/restored.pptx", "total_slides": 3}],
    )
    monkeypatch.setattr(
        restarted,
        "_verify_document",
        lambda *_args: {"passed": True, "checks": [{"name": "officecli", "passed": True}]},
    )

    completed = restarted.complete_pending_office_task(Session(), pending, 0.0)

    assert completed.metadata["task_event"]["task_id"] == task_id
    assert restarted._document_orchestrators[task_id].get_task(task_id).status == TaskStatus.DONE


def test_office_verification_issues_are_normalized_into_error_details(monkeypatch):
    get_task_runtime_registry().clear()
    agent = ConversationAgent.__new__(ConversationAgent)
    agent._office_runner = OfficeTaskRunner(agent)
    agent._document_orchestrators = {}
    monkeypatch.setattr(agent, "_elapsed_ms", lambda _started: 1)
    monkeypatch.setattr(
        agent,
        "_execute_logged_tool_batch",
        lambda *_args: [{"file_path": "/tmp/report.docx"}],
    )
    monkeypatch.setattr(
        agent,
        "_verify_document",
        lambda *_args: {"passed": False, "issues": ["Word 文档内容过少"]},
    )

    pending = agent._create_office_pending_message(
        doc_kind="docx",
        topic="校验失败任务",
        focus="overview",
        user_input="生成校验失败任务 Word 报告",
        plan_display="报告大纲",
        compose_payload={
            "template_id": "business_report_docx",
            "data": {},
            "filename": "校验失败任务",
        },
        stage_timings_ms={},
        research_summary={},
        response_started_at=0.0,
    )

    result = agent.complete_pending_office_task(Session(), pending, 0.0)

    assert result.metadata["task_event"]["status"] == "failed"
    assert "Word 文档内容过少" in result.content
