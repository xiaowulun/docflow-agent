"""
Orchestrator - 编排器

串联整个 agent 流程：
    upload -> analyze -> plan -> await_confirm -> execute -> verify -> done/failed

负责：
- 管理任务状态流转
- 调用各模块完成处理
- 记录审计事件
"""

from collections.abc import Callable
from datetime import datetime

from packages.agent_core.analyzer import analyze_file
from packages.agent_core.confirmation_gate import ConfirmationGate
from packages.agent_core.executor import Executor
from packages.agent_core.planner import generate_plan
from packages.agent_core.router import classify_task
from packages.agent_core.state_machine import validate_transition
from packages.agent_core.verifier import verify_results
from packages.schemas.events import EventType, TaskAuditLog
from packages.schemas.file import FileInfo
from packages.schemas.plan import Action, ExecutionPlan
from packages.schemas.task import (
    ConfirmationKind,
    ConfirmationRequest,
    ConfirmationStage,
    Task,
    TaskStatus,
)


class Orchestrator:
    """
    编排器，驱动整个任务流程。

    使用方式：
        orchestrator = Orchestrator()
        task = orchestrator.start(file_path, user_input)
        plan = orchestrator.analyze_and_plan(task.task_id)
        orchestrator.confirm(task.task_id)
        result = orchestrator.execute(task.task_id)
    """

    def __init__(self):
        self._tasks: dict[str, Task] = {}
        self._plans: dict[str, ExecutionPlan] = {}
        self._audit_logs: dict[str, TaskAuditLog] = {}
        self._executor = Executor()

    def start(self, file_path: str, user_input: str) -> Task:
        """
        开始新任务。

        Args:
            file_path: 上传的文件路径
            user_input: 用户指令

        Returns:
            Task 任务对象
        """
        # 创建文件信息
        file_info = FileInfo.from_path(file_path)

        # 创建任务
        task = Task(
            user_input=user_input,
            file_paths=[file_path],
        )

        # 创建审计日志
        audit_log = TaskAuditLog(task_id=task.task_id)

        # 存储
        self._tasks[task.task_id] = task
        self._audit_logs[task.task_id] = audit_log

        # 记录事件
        audit_log.add_event(
            EventType.TASK_CREATED,
            actor="user",
            file_path=file_path,
            user_input=user_input,
        )
        audit_log.add_event(
            EventType.FILE_UPLOADED,
            actor="system",
            filename=file_info.filename,
            file_type=file_info.file_type.value,
        )

        return task

    def start_planned_document(
        self,
        *,
        user_input: str,
        action: Action | list[Action],
        plan_display: str,
        expected_output: str = "",
    ) -> Task:
        """Register a document write that is already planned by the chat layer.

        The chat layer may still prepare research and presentation data, but it must
        not own the confirmation or lifecycle of a write.  This keeps file-backed
        document work on the same state machine as uploaded-file tasks.
        """
        task = Task(user_input=user_input)
        audit_log = TaskAuditLog(task_id=task.task_id)
        actions = action if isinstance(action, list) else [action]
        if not actions:
            raise ValueError("Document execution requires at least one planned action")
        plan = ExecutionPlan(
            task_id=task.task_id,
            intent=user_input,
            actions=actions,
            expected_output=expected_output,
        )

        self._tasks[task.task_id] = task
        self._plans[task.task_id] = plan
        self._audit_logs[task.task_id] = audit_log
        audit_log.add_event(EventType.TASK_CREATED, actor="user", user_input=user_input)

        validate_transition(task.status, TaskStatus.ANALYZING)
        task.update_status(TaskStatus.ANALYZING)
        audit_log.add_event(EventType.ANALYSIS_STARTED)
        audit_log.add_event(EventType.ANALYSIS_DONE, source="chat_document_plan")

        validate_transition(task.status, TaskStatus.PLANNED)
        task.update_status(TaskStatus.PLANNED)
        audit_log.add_event(
            EventType.PLAN_GENERATED,
            plan_id=plan.plan_id,
            plan_display=plan_display,
        )
        self._set_confirmation_request(
            task,
            audit_log,
            ConfirmationGate.build_plan_review_request(plan),
        )
        return task

    def start_ambiguity_document(
        self,
        *,
        user_input: str,
        ambiguities: list[str],
    ) -> Task:
        """Create a recoverable document task when more user input is required.

        A clarification is a task state, not a chat-only pseudo task.  Keeping a
        placeholder plan lets the same snapshot/restore path carry it until the
        user supplies enough information to replace it with a real write plan.
        """
        task = Task(user_input=user_input)
        audit_log = TaskAuditLog(task_id=task.task_id)
        plan = ExecutionPlan(
            task_id=task.task_id,
            intent="等待人工消解歧义",
            uncertainties=list(ambiguities),
        )
        self._tasks[task.task_id] = task
        self._plans[task.task_id] = plan
        self._audit_logs[task.task_id] = audit_log
        audit_log.add_event(EventType.TASK_CREATED, actor="user", user_input=user_input)

        validate_transition(task.status, TaskStatus.ANALYZING)
        task.update_status(TaskStatus.ANALYZING)
        audit_log.add_event(EventType.ANALYSIS_STARTED)
        audit_log.add_event(EventType.ANALYSIS_DONE, ambiguities=ambiguities)
        self._set_confirmation_request(
            task,
            audit_log,
            ConfirmationGate.build_ambiguity_request(
                ambiguities,
                stage=ConfirmationStage.ANALYZING,
                resume_from="planning",
            ),
        )
        return task

    def replace_ambiguity_with_planned_document(
        self,
        task_id: str,
        *,
        user_input: str,
        action: Action | list[Action],
        plan_display: str,
        expected_output: str = "",
    ) -> Task:
        """Resume an ambiguity task with its final document write plan."""
        task = self._tasks[task_id]
        audit_log = self._audit_logs[task_id]
        if task.confirmation_request is None or (
            task.confirmation_request.kind is not ConfirmationKind.AMBIGUITY_RESOLUTION
        ):
            raise ValueError("Task is not waiting for ambiguity resolution")

        actions = action if isinstance(action, list) else [action]
        if not actions:
            raise ValueError("Document execution requires at least one planned action")
        validate_transition(task.status, TaskStatus.ANALYZING)
        task.update_status(TaskStatus.ANALYZING)
        task.set_confirmation_request(None)
        task.user_input = user_input
        audit_log.add_event(EventType.ANALYSIS_STARTED, source="clarification_resume")
        audit_log.add_event(EventType.ANALYSIS_DONE, source="clarification_resume")

        plan = ExecutionPlan(
            task_id=task_id,
            intent=user_input,
            actions=actions,
            expected_output=expected_output,
        )
        self._plans[task_id] = plan
        validate_transition(task.status, TaskStatus.PLANNED)
        task.update_status(TaskStatus.PLANNED)
        audit_log.add_event(
            EventType.PLAN_GENERATED,
            plan_id=plan.plan_id,
            plan_display=plan_display,
        )
        self._set_confirmation_request(
            task,
            audit_log,
            ConfirmationGate.build_plan_review_request(plan),
        )
        return task

    def analyze_and_plan(self, task_id: str) -> ExecutionPlan:
        """
        分析文件并生成计划。

        Args:
            task_id: 任务 ID

        Returns:
            ExecutionPlan 执行计划
        """
        task = self._tasks[task_id]
        audit_log = self._audit_logs[task_id]

        # 状态: * -> analyzing
        if task.status != TaskStatus.ANALYZING:
            validate_transition(task.status, TaskStatus.ANALYZING)
            task.update_status(TaskStatus.ANALYZING)
        audit_log.add_event(EventType.ANALYSIS_STARTED)

        # 分析文件
        file_info = FileInfo.from_path(task.file_paths[0])
        analysis = analyze_file(file_info)
        audit_log.add_event(EventType.ANALYSIS_DONE)

        if analysis.ambiguities:
            request = ConfirmationGate.build_ambiguity_request(
                analysis.ambiguities,
                stage=ConfirmationStage.ANALYZING,
                resume_from="analysis",
            )
            self._set_confirmation_request(task, audit_log, request)
            # 这里先返回一个空计划占位，后续待用户补充信息后重试分析/规划。
            plan = ExecutionPlan(
                task_id=task.task_id,
                intent="等待人工消解歧义",
                uncertainties=list(analysis.ambiguities),
            )
            self._plans[task_id] = plan
            return plan

        # 判断任务类型
        task_type = classify_task(task.user_input, file_info.file_type)
        task.task_type = task_type

        # 生成计划
        plan = generate_plan(task_type, analysis, task.user_input)
        self._plans[task_id] = plan

        # 状态: analyzing -> planned
        validate_transition(task.status, TaskStatus.PLANNED)
        task.update_status(TaskStatus.PLANNED)
        audit_log.add_event(EventType.PLAN_GENERATED, plan_id=plan.plan_id)

        # 如果需要确认，进入等待状态
        if plan.uncertainties:
            request = ConfirmationGate.build_ambiguity_request(
                plan.uncertainties,
                stage=ConfirmationStage.PLANNED,
                resume_from="planning",
            )
            self._set_confirmation_request(task, audit_log, request)
        elif ConfirmationGate.needs_confirmation(plan):
            request = ConfirmationGate.build_plan_review_request(plan)
            self._set_confirmation_request(task, audit_log, request)

        return plan

    def get_plan_display(self, task_id: str) -> str:
        """获取计划的展示文本"""
        plan = self._plans[task_id]
        return ConfirmationGate.format_plan_for_display(plan)

    def confirm(self, task_id: str) -> ConfirmationRequest | None:
        """
        用户确认计划。

        Args:
            task_id: 任务 ID
        """
        task = self._tasks[task_id]
        audit_log = self._audit_logs[task_id]
        request = task.confirmation_request

        if request is None:
            raise ValueError("Task is not waiting for confirmation")

        next_status = self._resolve_post_confirm_status(request)
        validate_transition(task.status, next_status)
        task.set_confirmation_request(None)
        task.update_status(next_status)
        audit_log.add_event(
            EventType.CONFIRMATION_GIVEN,
            actor="user",
            request_kind=request.kind.value,
            resume_to=next_status.value,
        )
        return request

    def reject_confirmation(self, task_id: str) -> ConfirmationRequest | None:
        """用户拒绝当前确认请求"""
        task = self._tasks[task_id]
        audit_log = self._audit_logs[task_id]
        request = task.confirmation_request

        if request is None:
            raise ValueError("Task is not waiting for confirmation")

        task.set_confirmation_request(None)
        validate_transition(task.status, TaskStatus.REJECTED)
        task.update_status(TaskStatus.REJECTED)
        task.error_message = f"Confirmation rejected: {request.kind.value}"
        audit_log.add_event(
            EventType.CONFIRMATION_REJECTED,
            actor="user",
            request_kind=request.kind.value,
        )
        return request

    def fail_task(self, task_id: str, error_message: str) -> Task:
        """End a task when a prerequisite fails before document execution.

        Retrieval failures are runtime failures, not a new user ambiguity.  Keeping
        this transition here ensures callers do not mutate task state directly.
        """
        task = self._tasks[task_id]
        audit_log = self._audit_logs[task_id]
        validate_transition(task.status, TaskStatus.FAILED)
        task.set_confirmation_request(None)
        task.update_status(TaskStatus.FAILED)
        task.error_message = error_message
        audit_log.add_event(EventType.TASK_FAILED, error=error_message)
        return task

    def execute(self, task_id: str) -> dict:
        """
        执行计划并校验结果。

        Args:
            task_id: 任务 ID

        Returns:
            执行结果摘要
        """
        task = self._tasks[task_id]
        plan = self._plans[task_id]
        audit_log = self._audit_logs[task_id]

        if task.confirmation_request is not None:
            raise ValueError("Task is still waiting for confirmation")

        if task.status != TaskStatus.EXECUTING:
            validate_transition(task.status, TaskStatus.EXECUTING)
            task.update_status(TaskStatus.EXECUTING)

        # 记录执行开始
        audit_log.add_event(EventType.EXECUTION_STARTED)

        # 执行
        exec_results = self._executor.execute_plan(plan)

        for er in exec_results:
            audit_log.add_event(
                EventType.ACTION_EXECUTED,
                action_id=er.action.action_id,
                tool_name=er.action.tool_name,
                success=er.success,
            )

        # 检查是否有失败
        if any(not er.success for er in exec_results):
            validate_transition(task.status, TaskStatus.FAILED)
            task.update_status(TaskStatus.FAILED)
            task.error_message = next(er.error for er in exec_results if not er.success)
            audit_log.add_event(EventType.TASK_FAILED, error=task.error_message)
            return {"success": False, "error": task.error_message}

        # 状态: executing -> verifying
        validate_transition(task.status, TaskStatus.VERIFYING)
        task.update_status(TaskStatus.VERIFYING)
        audit_log.add_event(EventType.EXECUTION_DONE)

        # 校验
        audit_log.add_event(EventType.VERIFICATION_STARTED)
        verification = verify_results(plan, exec_results)
        audit_log.add_event(EventType.VERIFICATION_DONE, **verification.to_dict())

        if verification.passed:
            validate_transition(task.status, TaskStatus.DONE)
            task.update_status(TaskStatus.DONE)
            audit_log.add_event(EventType.TASK_COMPLETED)
        else:
            validate_transition(task.status, TaskStatus.FAILED)
            task.update_status(TaskStatus.FAILED)
            failed_check = next(
                (check for check in verification["checks"] if not check.get("passed", False)),
                {},
            )
            detail = str(verification.get("error") or failed_check.get("detail") or "unknown error")
            task.error_message = f"Verification failed: {detail}"
            audit_log.add_event(EventType.TASK_FAILED, error=task.error_message)

        return {
            "success": verification.passed,
            "verification": verification.to_dict(),
            "execution_results": [er.to_dict() for er in exec_results],
        }

    def execute_document(
        self,
        task_id: str,
        *,
        execute_action: Callable[[Action], dict],
        verify_action: Callable[[Action, dict], dict],
    ) -> dict:
        """Execute approved document actions through an injected adapter.

        The adapter performs Office-specific I/O.  The orchestrator remains the
        only owner of state transitions, audit events, failure handling and the
        verification decision.
        """
        task = self._tasks[task_id]
        plan = self._plans[task_id]
        audit_log = self._audit_logs[task_id]

        if task.confirmation_request is not None:
            raise ValueError("Task is still waiting for confirmation")
        if task.status != TaskStatus.EXECUTING:
            validate_transition(task.status, TaskStatus.EXECUTING)
            task.update_status(TaskStatus.EXECUTING)
        audit_log.add_event(EventType.EXECUTION_STARTED)

        execution_results = []
        execution_error: str | None = None
        for action in plan.actions:
            try:
                output = execute_action(action)
            except Exception as exc:
                output = {"error": str(exc)}
            if not isinstance(output, dict):
                output = {"result": output}
            error = output.get("error")
            execution_result = {
                "action_id": action.action_id,
                "tool_name": action.tool_name,
                "success": not bool(error),
                "output": output,
                "error": str(error) if error else None,
            }
            execution_results.append(execution_result)
            audit_log.add_event(
                EventType.ACTION_EXECUTED,
                action_id=action.action_id,
                tool_name=action.tool_name,
                success=execution_result["success"],
            )
            if error:
                execution_error = str(error)
                break

        task.output_paths = [
            file_path
            for result in execution_results
            if (
                file_path := str(
                    result["output"].get("file_path") or result["output"].get("output_path") or ""
                )
            )
        ]

        validate_transition(task.status, TaskStatus.VERIFYING)
        task.update_status(TaskStatus.VERIFYING)
        audit_log.add_event(EventType.EXECUTION_DONE)
        audit_log.add_event(EventType.VERIFICATION_STARTED)
        verification_checks = []
        verification_error = None
        all_verifications_passed = True
        for action, execution_result in zip(plan.actions, execution_results):
            if not execution_result["success"]:
                continue
            try:
                verification = verify_action(action, execution_result["output"])
            except Exception as exc:
                verification = {
                    "passed": False,
                    "checks": [],
                    "error": f"Verification failed: {exc}",
                }
            if not isinstance(verification, dict):
                verification = {
                    "passed": False,
                    "checks": [],
                    "error": "Invalid verification result",
                }
            verification_checks.extend(verification.get("checks") or [])
            if not verification.get("passed"):
                all_verifications_passed = False
                if verification_error is None:
                    verification_error = str(verification.get("error") or "Verification failed")
        verified_action_count = sum(1 for result in execution_results if result["success"])
        verification = {
            "passed": verified_action_count > 0
            and all_verifications_passed
            and verification_error is None
            and all(check.get("passed", False) for check in verification_checks),
            "checks": verification_checks,
            **({"error": verification_error} if verification_error else {}),
        }
        audit_log.add_event(EventType.VERIFICATION_DONE, **verification)

        if execution_error:
            validate_transition(task.status, TaskStatus.FAILED)
            task.update_status(TaskStatus.FAILED)
            task.error_message = execution_error
            audit_log.add_event(
                EventType.TASK_FAILED,
                error=task.error_message,
                verification_passed=verification["passed"],
            )
        elif verification["passed"]:
            validate_transition(task.status, TaskStatus.DONE)
            task.update_status(TaskStatus.DONE)
            audit_log.add_event(EventType.TASK_COMPLETED)
        else:
            validate_transition(task.status, TaskStatus.FAILED)
            task.update_status(TaskStatus.FAILED)
            task.error_message = f"Verification failed: {verification_error or 'check failed'}"
            audit_log.add_event(EventType.TASK_FAILED, error=task.error_message)

        return {
            "success": execution_error is None and verification["passed"],
            **({"error": execution_error} if execution_error else {}),
            "verification": verification,
            "execution_results": execution_results,
        }

    def get_task(self, task_id: str) -> Task | None:
        """获取任务"""
        return self._tasks.get(task_id)

    def get_audit_log(self, task_id: str) -> TaskAuditLog | None:
        """获取审计日志"""
        return self._audit_logs.get(task_id)

    def snapshot_task(self, task_id: str) -> dict:
        """Serialize the minimum state required to resume a planned document task."""
        task = self._tasks[task_id]
        plan = self._plans[task_id]
        audit_log = self._audit_logs.get(task_id)
        return {
            "task": task.model_dump(mode="json"),
            "plan": plan.model_dump(mode="json"),
            "audit_log": audit_log.model_dump(mode="json") if audit_log is not None else None,
        }

    @classmethod
    def restore_planned_document(cls, snapshot: dict) -> "Orchestrator":
        """Rebuild an orchestrator from persisted task metadata."""
        if not isinstance(snapshot, dict):
            raise ValueError("Invalid orchestrator snapshot")
        task_data = snapshot.get("task")
        plan_data = snapshot.get("plan")
        if not isinstance(task_data, dict) or not isinstance(plan_data, dict):
            raise ValueError("Incomplete orchestrator snapshot")

        orchestrator = cls()
        task = Task.model_validate(task_data)
        plan = ExecutionPlan.model_validate(plan_data)
        audit_log_data = snapshot.get("audit_log")
        audit_log = (
            TaskAuditLog.model_validate(audit_log_data)
            if isinstance(audit_log_data, dict)
            else TaskAuditLog(task_id=task.task_id)
        )
        orchestrator._tasks[task.task_id] = task
        orchestrator._plans[task.task_id] = plan
        orchestrator._audit_logs[task.task_id] = audit_log
        return orchestrator

    def _set_confirmation_request(
        self,
        task: Task,
        audit_log: TaskAuditLog,
        request: ConfirmationRequest,
    ) -> None:
        """将任务置为等待确认，并记录确认请求"""
        validate_transition(task.status, TaskStatus.AWAITING_CONFIRM)
        task.set_confirmation_request(request)
        task.update_status(TaskStatus.AWAITING_CONFIRM)
        audit_log.add_event(
            EventType.CONFIRMATION_REQUESTED,
            request_id=request.request_id,
            request_kind=request.kind.value,
            request_stage=request.stage.value,
            resume_from=request.resume_from,
        )

    @staticmethod
    def _resolve_post_confirm_status(request: ConfirmationRequest) -> TaskStatus:
        """根据确认请求类型决定确认后回到哪个状态"""
        if request.kind == ConfirmationKind.AMBIGUITY_RESOLUTION:
            return TaskStatus.ANALYZING
        return TaskStatus.EXECUTING

    def resume(self, task_id: str, user_input: str | None = None) -> ExecutionPlan:
        """在确认后继续推进任务，必要时带上新的用户补充说明"""
        task = self._tasks[task_id]

        if user_input and user_input.strip():
            task.user_input = user_input.strip()
            task.updated_at = datetime.now()

        return self.analyze_and_plan(task_id)
