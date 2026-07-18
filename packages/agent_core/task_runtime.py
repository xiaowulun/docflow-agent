"""
Shared runtime registry for document-task orchestrators.

The registry keeps the in-process owner for active tasks, while allowing
callers to restore a task from persisted message metadata when the runtime
instance is unavailable after a restart.
"""

from packages.agent_core.orchestrator import Orchestrator


class TaskRuntimeRegistry:
    def __init__(self) -> None:
        self._orchestrators: dict[str, Orchestrator] = {}

    def register(self, task_id: str, orchestrator: Orchestrator) -> Orchestrator:
        self._orchestrators[task_id] = orchestrator
        return orchestrator

    def get(self, task_id: str) -> Orchestrator | None:
        return self._orchestrators.get(task_id)

    def resolve(self, task_id: str, snapshot: dict | None = None) -> Orchestrator | None:
        orchestrator = self.get(task_id)
        if orchestrator is not None:
            return orchestrator
        if not snapshot:
            return None
        restored = Orchestrator.restore_planned_document(snapshot)
        self.register(task_id, restored)
        return restored

    def remove(self, task_id: str) -> None:
        self._orchestrators.pop(task_id, None)

    def clear(self) -> None:
        self._orchestrators.clear()


_task_runtime_registry: TaskRuntimeRegistry | None = None


def get_task_runtime_registry() -> TaskRuntimeRegistry:
    global _task_runtime_registry
    if _task_runtime_registry is None:
        _task_runtime_registry = TaskRuntimeRegistry()
    return _task_runtime_registry
