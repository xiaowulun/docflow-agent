"""
Task Service - 任务业务逻辑

封装任务相关的业务逻辑，供路由层调用。
后续可接入 SQLite 持久化。
"""

from packages.agent_core.orchestrator import Orchestrator
from packages.schemas.task import Task, TaskStatus


class TaskService:
    """任务服务"""

    def __init__(self):
        self._orchestrators: dict[str, Orchestrator] = {}

    def create_and_plan(self, file_path: str, user_input: str) -> dict:
        """创建任务并生成计划"""
        orchestrator = Orchestrator()
        task = orchestrator.start(file_path, user_input)
        plan = orchestrator.analyze_and_plan(task.task_id)
        planned_task = orchestrator.get_task(task.task_id) or task

        self._orchestrators[task.task_id] = orchestrator

        return {
            "task_id": task.task_id,
            "status": planned_task.status.value,
            "task_type": planned_task.task_type.value,
            "runtime_mode": planned_task.runtime_mode.value,
            "execution_path": planned_task.execution_path.value,
            "artifact_kind": "document",
            "input_sources": [
                {
                    "kind": "file",
                    "label": "上传文档",
                    "detail": file_path,
                }
            ],
            "plan_display": orchestrator.get_plan_display(task.task_id),
            "needs_confirmation": plan.needs_confirmation(),
            "confirmation_request": (
                planned_task.confirmation_request.model_dump()
                if planned_task.confirmation_request
                else None
            ),
        }

    def confirm_and_execute(
        self,
        task_id: str,
        confirmed: bool,
        user_input: str | None = None,
    ) -> dict:
        """确认并执行任务"""
        orchestrator = self._orchestrators.get(task_id)
        if not orchestrator:
            raise ValueError(f"Task {task_id} not found")

        if not confirmed:
            confirmation_request = orchestrator.reject_confirmation(task_id)
            task = orchestrator.get_task(task_id)
            return {
                "task_id": task_id,
                "status": task.status.value if task else TaskStatus.REJECTED.value,
                "task_type": task.task_type.value if task else None,
                "runtime_mode": task.runtime_mode.value if task else None,
                "execution_path": task.execution_path.value if task else None,
                "artifact_kind": "document",
                "plan_display": orchestrator.get_plan_display(task_id),
                "error": task.error_message if task else None,
                "confirmation_request": (
                    confirmation_request.model_dump()
                    if confirmation_request
                    else None
                ),
            }

        confirmed_request = orchestrator.confirm(task_id)
        task = orchestrator.get_task(task_id)
        if task is None:
            raise ValueError(f"Task {task_id} not found")

        if (
            confirmed_request
            and confirmed_request.kind == "ambiguity_resolution"
        ):
            plan = orchestrator.resume(task_id, user_input=user_input)
            resumed_task = orchestrator.get_task(task_id)
            if resumed_task is None:
                raise ValueError(f"Task {task_id} not found")
            return {
                "task_id": task_id,
                "status": resumed_task.status.value,
                "task_type": resumed_task.task_type.value,
                "runtime_mode": resumed_task.runtime_mode.value,
                "execution_path": resumed_task.execution_path.value,
                "artifact_kind": "document",
                "message": "Ambiguity resolved, task replanned.",
                "plan_display": orchestrator.get_plan_display(task_id),
                "error": resumed_task.error_message,
                "needs_confirmation": plan.needs_confirmation(),
                "confirmation_request": (
                    resumed_task.confirmation_request.model_dump()
                    if resumed_task.confirmation_request
                    else None
                ),
            }

        if task.status != TaskStatus.EXECUTING:
            return {
                "task_id": task_id,
                "status": task.status.value,
                "task_type": task.task_type.value,
                "runtime_mode": task.runtime_mode.value,
                "execution_path": task.execution_path.value,
                "artifact_kind": "document",
                "plan_display": orchestrator.get_plan_display(task_id),
                "error": task.error_message,
                "confirmation_request": (
                    task.confirmation_request.model_dump()
                    if task.confirmation_request
                    else None
                ),
            }

        result = orchestrator.execute(task_id)
        finished_task = orchestrator.get_task(task_id)

        return {
            "task_id": task_id,
            "status": "done" if result["success"] else "failed",
            "task_type": finished_task.task_type.value if finished_task else None,
            "runtime_mode": finished_task.runtime_mode.value if finished_task else None,
            "execution_path": finished_task.execution_path.value if finished_task else None,
            "artifact_kind": "document",
            "plan_display": orchestrator.get_plan_display(task_id),
            "error": finished_task.error_message if finished_task else None,
            "result": result,
        }

    def get_task(self, task_id: str) -> Task | None:
        """获取任务"""
        orchestrator = self._orchestrators.get(task_id)
        if not orchestrator:
            return None
        return orchestrator.get_task(task_id)

    def get_audit_log(self, task_id: str):
        """获取任务审计日志"""
        orchestrator = self._orchestrators.get(task_id)
        if not orchestrator:
            return None
        return orchestrator.get_audit_log(task_id)


_task_service: TaskService | None = None


def get_task_service() -> TaskService:
    global _task_service
    if _task_service is None:
        _task_service = TaskService()
    return _task_service
