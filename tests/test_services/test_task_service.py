from pathlib import Path

from apps.api.app.services.task_quality_store import TaskQualityStore
from apps.api.app.services.task_service import TaskService
from packages.agent_core.orchestrator import Orchestrator
from packages.agent_core.task_runtime import get_task_runtime_registry
from packages.schemas.file import FileAnalysis, FileInfo
from packages.schemas.plan import Action, ActionType, ExecutionPlan
from packages.schemas.task import TaskStatus, TaskType


def _make_file(tmp_path: Path, name: str) -> str:
    path = tmp_path / name
    path.write_text("stub", encoding="utf-8")
    return str(path)


def test_task_service_can_restore_uploaded_document_task_from_snapshot(monkeypatch, tmp_path: Path):
    registry = get_task_runtime_registry()
    registry.clear()
    file_path = _make_file(tmp_path, "sample.docx")
    service = TaskService(TaskQualityStore(database_path=tmp_path / "task-quality.db"))

    def fake_analyze(file_info: FileInfo) -> FileAnalysis:
        return FileAnalysis(file_info=file_info, text_content="existing text")

    def fake_plan(
        task_type: TaskType,
        analysis: FileAnalysis,
        user_input: str,
    ) -> ExecutionPlan:
        return ExecutionPlan(
            task_id="will-be-overwritten",
            intent="写入文档内容",
            actions=[
                Action(
                    tool_name="insert_text_by_anchor",
                    action_type=ActionType.WRITE,
                    description="按锚点写入文档",
                    params={"path": analysis.file_info.file_path},
                    requires_confirmation=True,
                )
            ],
            expected_output="生成更新后的 Word 文件",
        )

    def fake_execute(self: Orchestrator, task_id: str) -> dict:
        task = self.get_task(task_id)
        assert task is not None
        task.update_status(TaskStatus.DONE)
        return {
            "success": True,
            "verification": {"passed": True, "checks": []},
            "execution_results": [],
        }

    monkeypatch.setattr("packages.agent_core.orchestrator.analyze_file", fake_analyze)
    monkeypatch.setattr(
        "packages.agent_core.orchestrator.classify_task",
        lambda user_input, file_type: TaskType.WORD_WRITE,
    )
    monkeypatch.setattr("packages.agent_core.orchestrator.generate_plan", fake_plan)
    monkeypatch.setattr(Orchestrator, "execute", fake_execute)

    created = service.create_and_plan(file_path, "请按模板写入内容")
    task_id = created["task_id"]
    registry.clear()

    completed = service.confirm_and_execute(task_id, True)

    assert completed["status"] == "done"
    assert completed["task_snapshot"]["task"]["status"] == "done"
    restored = service.get_task(task_id)
    assert restored is not None
    assert restored.status == TaskStatus.DONE
    registry.clear()
    assert service.get_task(task_id).status == TaskStatus.DONE
    assert service.get_audit_log(task_id) is not None
