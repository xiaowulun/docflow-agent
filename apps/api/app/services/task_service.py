"""
Task Service - 任务业务逻辑

封装任务相关的业务逻辑，供路由层调用。
任务快照与质量记录由 SQLite 持久化，运行时对象仍只负责当前执行。
"""

from apps.api.app.services.task_quality_store import TaskQualityStore, get_task_quality_store
from packages.agent_core.orchestrator import Orchestrator
from packages.agent_core.task_runtime import get_task_runtime_registry
from packages.schemas.task import Task, TaskStatus


class TaskService:
    """任务服务"""

    def __init__(self, quality_store: TaskQualityStore | None = None):
        self._runtime = get_task_runtime_registry()
        self._quality_store = quality_store or get_task_quality_store()

    def _resolve_or_restore(self, task_id: str, task_snapshot: dict | None = None) -> Orchestrator:
        task_snapshot = task_snapshot or self._quality_store.get_task_snapshot(task_id)
        orchestrator = self._runtime.resolve(task_id, task_snapshot)
        if not orchestrator:
            raise ValueError(f"Task {task_id} not found")
        return orchestrator

    @staticmethod
    def _input_sources(task: Task | None) -> list[dict] | None:
        if not task or not task.file_paths:
            return None
        return [
            {
                "kind": "file",
                "label": "上传文档",
                "detail": file_path,
            }
            for file_path in task.file_paths
        ]

    def _build_task_response(
        self,
        orchestrator: Orchestrator,
        task_id: str,
        *,
        task: Task | None = None,
        plan_display: str | None = None,
        message: str | None = None,
        result: dict | None = None,
        confirmation_request: dict | None = None,
        needs_confirmation: bool | None = None,
    ) -> dict:
        current_task = task or orchestrator.get_task(task_id)
        response = {
            "task_id": task_id,
            "status": current_task.status.value if current_task else TaskStatus.FAILED.value,
            "task_type": current_task.task_type.value if current_task else None,
            "runtime_mode": current_task.runtime_mode.value if current_task else None,
            "execution_path": current_task.execution_path.value if current_task else None,
            "artifact_kind": "document",
            "input_sources": self._input_sources(current_task),
            "plan_display": (
                plan_display if plan_display is not None else orchestrator.get_plan_display(task_id)
            ),
            "error": current_task.error_message if current_task else None,
            "task_snapshot": (
                orchestrator.snapshot_task(task_id) if current_task is not None else None
            ),
        }
        if message is not None:
            response["message"] = message
        if result is not None:
            response["result"] = result
        if confirmation_request is not None:
            response["confirmation_request"] = confirmation_request
        elif current_task and current_task.confirmation_request is not None:
            response["confirmation_request"] = current_task.confirmation_request.model_dump()
        else:
            response["confirmation_request"] = None
        if needs_confirmation is not None:
            response["needs_confirmation"] = needs_confirmation
        return response

    def create_and_plan(self, file_path: str, user_input: str) -> dict:
        """创建任务并生成计划"""
        orchestrator = Orchestrator()
        task = orchestrator.start(file_path, user_input)
        plan = orchestrator.analyze_and_plan(task.task_id)
        planned_task = orchestrator.get_task(task.task_id) or task

        self._runtime.register(task.task_id, orchestrator)
        response = self._build_task_response(
            orchestrator,
            task.task_id,
            task=planned_task,
            needs_confirmation=plan.needs_confirmation(),
        )
        self._persist_response(response)
        return response

    def confirm_and_execute(
        self,
        task_id: str,
        confirmed: bool,
        user_input: str | None = None,
        task_snapshot: dict | None = None,
    ) -> dict:
        """确认并执行任务"""
        orchestrator = self._resolve_or_restore(task_id, task_snapshot)

        if not confirmed:
            confirmation_request = orchestrator.reject_confirmation(task_id)
            task = orchestrator.get_task(task_id)
            response = self._build_task_response(
                orchestrator,
                task_id,
                task=task,
                confirmation_request=(
                    confirmation_request.model_dump() if confirmation_request else None
                ),
            )
            self._persist_response(response)
            return response

        confirmed_request = orchestrator.confirm(task_id)
        task = orchestrator.get_task(task_id)
        if task is None:
            raise ValueError(f"Task {task_id} not found")

        if confirmed_request and confirmed_request.kind == "ambiguity_resolution":
            plan = orchestrator.resume(task_id, user_input=user_input)
            resumed_task = orchestrator.get_task(task_id)
            if resumed_task is None:
                raise ValueError(f"Task {task_id} not found")
            response = self._build_task_response(
                orchestrator,
                task_id,
                task=resumed_task,
                message="Ambiguity resolved, task replanned.",
                needs_confirmation=plan.needs_confirmation(),
            )
            self._persist_response(response)
            return response

        if task.status != TaskStatus.EXECUTING:
            response = self._build_task_response(orchestrator, task_id, task=task)
            self._persist_response(response)
            return response

        result = orchestrator.execute(task_id)
        finished_task = orchestrator.get_task(task_id)
        response = self._build_task_response(
            orchestrator,
            task_id,
            task=finished_task,
            result=result,
        )
        self._persist_response(response)
        return response

    def _persist_response(self, response: dict) -> None:
        self._quality_store.upsert_task_event(response)

    def get_task(self, task_id: str) -> Task | None:
        """获取任务"""
        orchestrator = self._runtime.get(task_id)
        if not orchestrator:
            try:
                orchestrator = self._resolve_or_restore(task_id)
            except ValueError:
                return None
        if not orchestrator:
            return None
        return orchestrator.get_task(task_id)

    def get_audit_log(self, task_id: str):
        """获取任务审计日志"""
        orchestrator = self._runtime.get(task_id)
        if not orchestrator:
            try:
                orchestrator = self._resolve_or_restore(task_id)
            except ValueError:
                return None
        if not orchestrator:
            return None
        return orchestrator.get_audit_log(task_id)


_task_service: TaskService | None = None


def get_task_service() -> TaskService:
    global _task_service
    if _task_service is None:
        _task_service = TaskService()
    return _task_service
