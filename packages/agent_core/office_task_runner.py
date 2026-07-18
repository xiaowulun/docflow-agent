"""
Office task runner.

承接聊天驱动的 Office 文档任务生命周期：
- 计划待确认消息
- 已确认后的成品生成
- 拒绝处理
- 歧义澄清后的继续规划
- 对应的流式事件包装
"""

from __future__ import annotations

import json
from collections.abc import Generator
from pathlib import Path
from typing import Any

from packages.schemas.conversation import Message, Session, SessionStatus


class OfficeTaskRunner:
    def __init__(self, owner: Any):
        self._owner = owner

    def build_inflight_office_task_event(
        self,
        doc_kind: str,
        topic: str,
        focus: str,
        status: str,
        message: str,
        *,
        plan_display: str = "",
        error: str | None = None,
        user_input: str = "",
        compose_payload: dict | None = None,
        research_summary: dict | None = None,
        job_id: str | None = None,
    ) -> dict:
        noun = "PPT" if doc_kind == "ppt" else "Word 报告"
        compose_label = "生成演示文稿" if doc_kind == "ppt" else "生成文档成品"
        focus_label = "研究型" if focus == "research" else "资料增强型"
        steps_map = {
            "analyzing": [
                {"label": "确认主题与范围", "status": "active"},
                {"label": "检索外部资料", "status": "pending"},
                {"label": "结构化整理", "status": "pending"},
                {"label": compose_label, "status": "pending"},
                {"label": "落盘与结果校验", "status": "pending"},
            ],
            "planned": [
                {"label": "确认主题与范围", "status": "done"},
                {"label": "检索外部资料", "status": "done"},
                {"label": "结构化整理", "status": "done"},
                {"label": compose_label, "status": "pending"},
                {"label": "落盘与结果校验", "status": "pending"},
            ],
            "executing": [
                {"label": "确认主题与范围", "status": "done"},
                {"label": "检索外部资料", "status": "done"},
                {"label": "结构化整理", "status": "done"},
                {"label": compose_label, "status": "active"},
                {"label": "落盘与结果校验", "status": "pending"},
            ],
            "done": [
                {"label": "确认主题与范围", "status": "done"},
                {"label": "检索外部资料", "status": "done"},
                {"label": "结构化整理", "status": "done"},
                {"label": compose_label, "status": "done"},
                {"label": "落盘与结果校验", "status": "done"},
            ],
            "failed": [
                {"label": "确认主题与范围", "status": "done"},
                {"label": "处理失败", "status": "failed"},
            ],
        }
        return {
            "task_id": job_id or f"office_{doc_kind}_{topic}",
            "status": status,
            "task_type": f"{focus_label}{noun}",
            "message": message,
            "plan_display": plan_display,
            "steps": steps_map.get(status, []),
            "error": error,
            **self._owner._build_office_task_context(
                user_input=user_input,
                doc_kind=doc_kind,
                topic=topic,
                compose_payload=compose_payload,
                research_summary=research_summary,
            ),
        }

    def build_progress_event(
        self,
        doc_kind: str,
        topic: str,
        focus: str,
        stage: str,
        *,
        user_input: str = "",
        compose_payload: dict | None = None,
        research_summary: dict | None = None,
        job_id: str | None = None,
    ) -> dict:
        noun = "PPT" if doc_kind == "ppt" else "Word 文档"
        messages = {
            "retrieval": "正在为你检索资料...",
            "synthesis": "正在整理内容结构...",
            "compose": f"正在生成{noun}...",
        }
        labels = {
            "retrieval": "检索资料",
            "synthesis": "整理内容结构",
            "compose": f"生成{noun}",
        }
        ordered = ["retrieval", "synthesis", "compose"]
        current_index = ordered.index(stage) if stage in ordered else 0
        steps = []
        for index, item in enumerate(ordered):
            if index < current_index:
                state = "done"
            elif index == current_index:
                state = "active"
            else:
                state = "pending"
            steps.append({"label": labels[item], "status": state})

        return {
            "task_id": job_id or f"office_{doc_kind}_{topic}",
            "status": "executing" if stage == "compose" else "analyzing",
            "task_type": noun,
            "message": messages.get(stage, "处理中..."),
            "steps": steps,
            **self._owner._build_office_task_context(
                user_input=user_input,
                doc_kind=doc_kind,
                topic=topic,
                compose_payload=compose_payload,
                research_summary=research_summary,
            ),
        }

    def build_output_file_ref(
        self,
        tool_result: dict,
        fallback_file_path: str,
    ) -> list[dict]:
        file_path = str(tool_result.get("file_path") or fallback_file_path).strip()
        if not file_path:
            return []
        title = (
            str(tool_result.get("content_title") or "").strip()
            or Path(file_path).stem
            or "生成文件"
        )
        output_format = (
            str(tool_result.get("output_format") or "").strip()
            or Path(file_path).suffix.lstrip(".").lower()
            or "file"
        )
        return [
            {
                "content_id": tool_result.get("content_id"),
                "title": title,
                "file_path": file_path,
                "output_format": output_format,
            }
        ]

    def create_office_pending_message(
        self,
        *,
        doc_kind: str,
        topic: str,
        focus: str,
        user_input: str,
        plan_display: str,
        compose_payload: dict,
        stage_timings_ms: dict[str, int],
        research_summary: dict,
        response_started_at: float,
        orchestrator_task_id: str | None = None,
        task_snapshot: dict | None = None,
        confirmation_request: dict | None = None,
    ) -> Message:
        if not orchestrator_task_id or not task_snapshot:
            raise ValueError("Office pending message requires orchestrator task state")
        if not confirmation_request:
            raise ValueError("Office pending message requires confirmation request")
        noun = "PPT" if doc_kind == "ppt" else "Word 报告"
        focus_label = "研究型" if focus == "research" else "资料增强型"
        task_event = {
            "task_id": orchestrator_task_id,
            "status": "awaiting_confirm",
            # Keep the canonical recovery state with the visible task event so it
            # is persisted with the task record, not only inside chat metadata.
            "task_snapshot": task_snapshot,
            "task_type": f"{focus_label}{noun}",
            "message": f"已完成资料检索和结构规划，等待你确认后生成 {noun} 文件。",
            "plan_display": plan_display,
            "steps": [
                {"label": "确认主题与范围", "status": "done"},
                {"label": "检索外部资料", "status": "done"},
                {"label": "结构化整理", "status": "done"},
                {
                    "label": f"生成{'演示文稿' if doc_kind == 'ppt' else '文档成品'}",
                    "status": "pending",
                },
                {"label": "落盘与结果校验", "status": "pending"},
            ],
            "confirmation_request": confirmation_request,
            **self._owner._build_office_task_context(
                user_input=user_input,
                doc_kind=doc_kind,
                topic=topic,
                compose_payload=compose_payload,
                research_summary=research_summary,
            ),
        }
        return Message(
            role="assistant",
            content=f"我已经整理好《{topic}》的{noun}计划。你确认后，我再正式创建文件并写入内容。",
            metadata={
                "response_ms": self._owner._elapsed_ms(response_started_at),
                "stage_timings_ms": stage_timings_ms,
                "task_event": task_event,
                "office_task_payload": {
                    "orchestrator_task_id": orchestrator_task_id,
                    "task_snapshot": task_snapshot,
                    "doc_kind": doc_kind,
                    "topic": topic,
                    "focus": focus,
                    "user_input": user_input,
                    "compose_payload": compose_payload,
                    "plan_display": plan_display,
                    "stage_timings_ms": stage_timings_ms,
                    "research_summary": research_summary,
                },
            },
        )

    def complete_pending_office_task(
        self,
        session: Session,
        pending_message: Message,
        response_started_at: float,
        *,
        orchestrator: Any | None = None,
    ) -> Message:
        payload = pending_message.metadata.get("office_task_payload") or {}
        if not payload.get("orchestrator_task_id") or orchestrator is None:
            return self._orchestrator_unavailable_message(pending_message, response_started_at)
        return self._complete_orchestrated_office_task(
            session,
            pending_message,
            response_started_at,
            orchestrator,
        )

    def _complete_orchestrated_office_task(
        self,
        session: Session,
        pending_message: Message,
        response_started_at: float,
        orchestrator: Any,
    ) -> Message:
        """Delegate lifecycle decisions to Orchestrator; keep Office I/O local."""
        payload = pending_message.metadata.get("office_task_payload") or {}
        task_id = str(payload["orchestrator_task_id"])
        doc_kind = str(payload.get("doc_kind") or "docx")
        topic = str(payload.get("topic") or "").strip()
        focus = str(payload.get("focus") or "overview")
        user_input = str(payload.get("user_input") or "")
        compose_payload = dict(payload.get("compose_payload") or {})
        plan_display = str(payload.get("plan_display") or "")
        research_summary = dict(payload.get("research_summary") or {})

        orchestrator.confirm(task_id)

        def execute_action(action) -> dict:
            results = self._owner._execute_logged_tool_batch(
                session,
                f"我根据已确认的计划开始生成{'PPT' if doc_kind == 'ppt' else 'Word 报告'}。",
                [(action.tool_name, action.params)],
            )
            return results[0] if results else {"error": "未生成结果"}

        def verify_action(_action, output: dict) -> dict:
            file_path = str(output.get("file_path") or "")
            if not file_path:
                return {
                    "passed": False,
                    "checks": [
                        {"name": "output_file", "passed": False, "detail": "未返回文件路径"}
                    ],
                }
            verification = self._owner._verify_document(file_path, doc_kind, compose_payload)
            return self._normalize_verification_result(verification)

        result = orchestrator.execute_document(
            task_id,
            execute_action=execute_action,
            verify_action=verify_action,
        )
        task = orchestrator.get_task(task_id)
        output = (result.get("execution_results") or [{}])[0].get("output") or {}
        file_path = str(output.get("file_path") or "")
        output_files = self.build_output_file_ref(output, file_path)
        task_event = self.build_inflight_office_task_event(
            doc_kind,
            topic,
            focus,
            "done" if result.get("success") else "failed",
            "文档已生成并通过校验。" if result.get("success") else "文档生成或校验失败。",
            plan_display=plan_display,
            error=(task.error_message if task else result.get("error")),
            user_input=user_input,
            compose_payload=compose_payload,
            research_summary=research_summary,
            job_id=task_id,
        )
        task_event["result"] = result
        task_event["task_snapshot"] = orchestrator.snapshot_task(task_id)
        if output_files:
            task_event["result"]["output_files"] = output_files

        # The source draft remains intact until verification passes. Only then
        # may the new artifact become the session's current content binding.
        if result.get("success") and output.get("content_id"):
            session.active_content_id = str(output["content_id"])
            session.active_content_title = str(output.get("title") or topic)

        noun = "PPT" if doc_kind == "ppt" else "Word 报告"
        if result.get("success"):
            reply = f"已为你生成《{topic}》{noun}，文件是 {file_path}。"
        else:
            error = (task.error_message if task else result.get("error")) or "请查看校验结果"
            reply = f"{noun}生成失败：{error}"
        return Message(
            role="assistant",
            content=reply,
            metadata={
                "response_ms": self._owner._elapsed_ms(response_started_at),
                "task_event": task_event,
                **({"output_files": output_files} if output_files else {}),
            },
        )

    @staticmethod
    def _normalize_verification_result(verification: dict | object) -> dict:
        if not isinstance(verification, dict):
            return {"passed": False, "checks": [], "error": "无效的文档校验结果"}

        checks = list(verification.get("checks") or [])
        issues = [str(issue) for issue in (verification.get("issues") or []) if str(issue).strip()]
        if not checks and issues:
            checks = [
                {
                    "name": "document_quality",
                    "passed": False,
                    "detail": issue,
                }
                for issue in issues
            ]
        passed = bool(verification.get("passed"))
        if checks:
            passed = passed and all(bool(check.get("passed")) for check in checks)
        error = verification.get("error")
        if not passed and not error:
            failed_details = [
                str(check.get("detail") or "") for check in checks if not check.get("passed")
            ]
            error = "; ".join(detail for detail in failed_details if detail) or "; ".join(issues)

        normalized = {
            "passed": passed,
            "checks": checks,
        }
        if error:
            normalized["error"] = str(error)
        for key in ("actual_pages",):
            if key in verification:
                normalized[key] = verification[key]
        return normalized

    def _reject_orchestrated_office_task(
        self,
        pending_message: Message,
        response_started_at: float,
        orchestrator: Any,
    ) -> Message:
        payload = pending_message.metadata.get("office_task_payload") or {}
        task_id = str(payload["orchestrator_task_id"])
        doc_kind = str(payload.get("doc_kind") or "docx")
        topic = str(payload.get("topic") or "").strip()
        focus = str(payload.get("focus") or "overview")
        noun = "PPT" if doc_kind == "ppt" else "Word 报告"
        orchestrator.reject_confirmation(task_id)
        task_event = self.build_inflight_office_task_event(
            doc_kind,
            topic,
            focus,
            "failed",
            f"已按你的要求停止生成 {noun} 文件。",
            plan_display=str(payload.get("plan_display") or ""),
            user_input=str(payload.get("user_input") or ""),
            compose_payload=dict(payload.get("compose_payload") or {}),
            research_summary=dict(payload.get("research_summary") or {}),
            job_id=task_id,
        )
        task_event["status"] = "rejected"
        task_event["task_snapshot"] = orchestrator.snapshot_task(task_id)
        return Message(
            role="assistant",
            content=f"已停止《{topic}》的{noun}生成，不会创建文件。",
            metadata={
                "response_ms": self._owner._elapsed_ms(response_started_at),
                "task_event": task_event,
            },
        )

    def _orchestrator_unavailable_message(
        self,
        pending_message: Message,
        response_started_at: float,
    ) -> Message:
        """Fail closed when a persisted chat task cannot recover its runtime."""
        payload = pending_message.metadata.get("office_task_payload") or {}
        task_id = str(payload.get("orchestrator_task_id") or "office_task")
        return Message(
            role="assistant",
            content="该文档任务的运行状态已不可恢复。为避免绕过确认与校验，请重新发起生成请求。",
            metadata={
                "response_ms": self._owner._elapsed_ms(response_started_at),
                "task_event": {
                    "task_id": task_id,
                    "status": "failed",
                    "task_type": "Office 任务",
                    "message": "任务运行状态不可恢复，未执行文件写入。",
                    "error": "Task runtime unavailable",
                },
            },
        )

    def reject_pending_office_task(
        self,
        pending_message: Message,
        response_started_at: float,
        *,
        orchestrator: Any | None = None,
    ) -> Message:
        payload = pending_message.metadata.get("office_task_payload") or {}
        if not payload.get("orchestrator_task_id") or orchestrator is None:
            return self._orchestrator_unavailable_message(pending_message, response_started_at)
        return self._reject_orchestrated_office_task(
            pending_message,
            response_started_at,
            orchestrator,
        )

    def resume_pending_office_clarification(
        self,
        session: Session,
        pending_message: Message,
        user_input: str,
        response_started_at: float,
    ) -> Message:
        payload = dict(pending_message.metadata.get("office_clarification_payload") or {})
        task_id = str(payload.get("orchestrator_task_id") or "")
        orchestrator = self._owner._resolve_document_orchestrator(
            task_id,
            payload.get("task_snapshot"),
        )
        if not task_id or orchestrator is None:
            return Message(
                role="assistant",
                content="该文档任务的运行状态已不可恢复。请重新发起生成请求。",
                metadata={
                    "response_ms": self._owner._elapsed_ms(response_started_at),
                    "task_event": {
                        "task_id": task_id,
                        "status": "failed",
                        "runtime_mode": "document",
                        "message": "任务运行状态不可恢复，未执行文件写入。",
                        "error": "Task runtime unavailable",
                    },
                },
            )
        doc_kind = str(payload.get("doc_kind") or "ppt")
        topic = str(payload.get("topic") or "").strip()
        original_user_input = str(payload.get("original_user_input") or "").strip()
        topic = self._topic_for_clarification_resume(doc_kind, topic, original_user_input)
        merged_input = (
            f"{original_user_input}\n补充修改要求：{user_input}".strip()
            if original_user_input
            else user_input
        )
        next_payload = self._owner._prepare_office_task_payload(
            session,
            merged_input,
            doc_kind,
            topic_override=topic or None,
        )
        if next_payload is None:
            return Message(
                role="assistant",
                content="我还没拿到足够信息来继续生成。请直接说要改哪些页面、补什么数据或换什么重点。",
                metadata={
                    "response_ms": self._owner._elapsed_ms(response_started_at),
                },
            )

        topic = str(next_payload.get("topic") or "").strip()
        focus = str(next_payload.get("focus") or "overview")
        clarification_message = str(next_payload.get("clarification_message") or "").strip()
        if clarification_message:
            return self._owner._create_office_clarification_message(
                doc_kind=doc_kind,
                topic=topic,
                focus=focus,
                clarification_message=clarification_message,
                original_user_input=merged_input,
                response_started_at=response_started_at,
                orchestrator=orchestrator,
                task_id=task_id,
            )
        if next_payload.get("error"):
            return Message(
                role="assistant",
                content=str(next_payload["error"]),
                metadata={
                    "response_ms": self._owner._elapsed_ms(response_started_at),
                },
            )
        return self._owner._create_office_pending_message(
            doc_kind=doc_kind,
            topic=topic,
            focus=focus,
            user_input=str(next_payload.get("user_input") or merged_input),
            plan_display=str(next_payload.get("plan_display") or ""),
            compose_payload=dict(next_payload.get("compose_payload") or {}),
            stage_timings_ms=dict(next_payload.get("stage_timings_ms") or {}),
            research_summary=dict(next_payload.get("research_summary") or {}),
            response_started_at=response_started_at,
            orchestrator=orchestrator,
            task_id=task_id,
        )

    def stream_resume_pending_office_clarification(
        self,
        session: Session,
        pending_message: Message,
        user_input: str,
        response_started_at: float,
    ) -> Generator[str, None, None]:
        payload = dict(pending_message.metadata.get("office_clarification_payload") or {})
        task_id = str(payload.get("orchestrator_task_id") or "")
        orchestrator = self._owner._resolve_document_orchestrator(
            task_id,
            payload.get("task_snapshot"),
        )
        doc_kind = str(payload.get("doc_kind") or "ppt")
        focus = str(payload.get("focus") or "overview")
        topic = str(payload.get("topic") or "").strip()
        original_user_input = str(payload.get("original_user_input") or "").strip()
        topic = self._topic_for_clarification_resume(doc_kind, topic, original_user_input)
        merged_input = (
            f"{original_user_input}\n补充修改要求：{user_input}".strip()
            if original_user_input
            else user_input
        )
        if not task_id or orchestrator is None:
            failed = Message(
                role="assistant",
                content="该文档任务的运行状态已不可恢复。请重新发起生成请求。",
                metadata={
                    "response_ms": self._owner._elapsed_ms(response_started_at),
                    "task_event": {
                        "task_id": task_id,
                        "status": "failed",
                        "runtime_mode": "document",
                        "message": "任务运行状态不可恢复，未执行文件写入。",
                        "error": "Task runtime unavailable",
                    },
                },
            )
            session.messages.append(failed)
            session.status = SessionStatus.ERROR
            session.touch()
            yield f"\0TASK_EVENT:{json.dumps(failed.metadata['task_event'], ensure_ascii=False)}\0"
            yield failed.content
            yield "\0DONE\0"
            return
        payload_start_index = len(session.messages)
        next_payload = self._owner._prepare_office_task_payload(
            session,
            merged_input,
            doc_kind,
            topic_override=topic or None,
        )
        yield from self._owner._yield_logged_tool_events(session, payload_start_index)

        if next_payload is None:
            fallback = (
                "我还没拿到足够信息来继续生成。请直接说要改哪些页面、补什么数据或换什么重点。"
            )
            session.messages.append(
                Message(
                    role="assistant",
                    content=fallback,
                    metadata={"response_ms": self._owner._elapsed_ms(response_started_at)},
                )
            )
            session.status = SessionStatus.AWAITING_CONFIRMATION
            session.touch()
            yield fallback
            yield "\0DONE\0"
            return

        topic = str(next_payload.get("topic") or "").strip()
        focus = str(next_payload.get("focus") or "overview")
        clarification_message = str(next_payload.get("clarification_message") or "").strip()
        if clarification_message:
            clarification_reply = self._owner._create_office_clarification_message(
                doc_kind=doc_kind,
                topic=topic,
                focus=focus,
                clarification_message=clarification_message,
                original_user_input=merged_input,
                response_started_at=response_started_at,
                orchestrator=orchestrator,
                task_id=task_id,
            )
            session.messages.append(clarification_reply)
            session.status = SessionStatus.AWAITING_CONFIRMATION
            session.touch()
            clarification_event = clarification_reply.metadata["task_event"]
            yield f"\0TASK_EVENT:{json.dumps(clarification_event, ensure_ascii=False)}\0"
            yield clarification_message
            yield "\0DONE\0"
            return

        if next_payload.get("error"):
            error_text = str(next_payload["error"])
            orchestrator.fail_task(task_id, error_text)
            failed_event = self.build_inflight_office_task_event(
                doc_kind,
                topic,
                focus,
                "failed",
                error_text,
                error=error_text,
                user_input=merged_input,
                job_id=task_id,
            )
            failed_event["task_snapshot"] = orchestrator.snapshot_task(task_id)
            session.messages.append(
                Message(
                    role="assistant",
                    content=error_text,
                    metadata={
                        "response_ms": self._owner._elapsed_ms(response_started_at),
                        "task_event": failed_event,
                    },
                )
            )
            session.status = SessionStatus.ERROR
            session.touch()
            yield f"\0TASK_EVENT:{json.dumps(failed_event, ensure_ascii=False)}\0"
            yield error_text
            yield "\0DONE\0"
            return

        pending_reply = self._owner._create_office_pending_message(
            doc_kind=doc_kind,
            topic=topic,
            focus=focus,
            user_input=str(next_payload.get("user_input") or merged_input),
            plan_display=str(next_payload.get("plan_display") or ""),
            compose_payload=dict(next_payload.get("compose_payload") or {}),
            stage_timings_ms=dict(next_payload.get("stage_timings_ms") or {}),
            research_summary=dict(next_payload.get("research_summary") or {}),
            response_started_at=response_started_at,
            orchestrator=orchestrator,
            task_id=task_id,
        )
        session.messages.append(pending_reply)
        session.status = SessionStatus.AWAITING_CONFIRMATION
        session.touch()
        pending_event = pending_reply.metadata["task_event"]
        yield f"\0TASK_EVENT:{json.dumps(pending_event, ensure_ascii=False)}\0"
        yield pending_reply.content
        yield "\0DONE\0"

    def _topic_for_clarification_resume(
        self,
        doc_kind: str,
        stored_topic: str,
        original_user_input: str,
    ) -> str:
        """Recover the initial topic when legacy clarification state contains edit prose."""
        extractor_name = (
            "_extract_direct_ppt_topic" if doc_kind == "ppt" else "_extract_direct_docx_topic"
        )
        extractor = getattr(self._owner, extractor_name, None)
        extracted = extractor(original_user_input) if callable(extractor) else None
        return str(extracted or stored_topic).strip()

    def stream_complete_pending_office_task(
        self,
        session: Session,
        pending_message: Message,
        response_started_at: float,
        *,
        orchestrator: Any | None = None,
    ) -> Generator[str, None, None]:
        payload = pending_message.metadata.get("office_task_payload") or {}
        if not payload.get("orchestrator_task_id") or orchestrator is None:
            final_message = self._orchestrator_unavailable_message(
                pending_message,
                response_started_at,
            )
            session.messages.append(final_message)
            session.status = SessionStatus.ERROR
            session.touch()
            task_event = final_message.metadata["task_event"]
            yield f"\0TASK_EVENT:{json.dumps(task_event, ensure_ascii=False)}\0"
            yield final_message.content
            yield "\0DONE\0"
            return
        doc_kind = str(payload.get("doc_kind") or "docx")
        topic = str(payload.get("topic") or "").strip()
        focus = str(payload.get("focus") or "overview")
        user_input = str(payload.get("user_input") or "")
        compose_payload = dict(payload.get("compose_payload") or {})
        research_summary = dict(payload.get("research_summary") or {})
        task_id = str(payload.get("orchestrator_task_id") or "") or "office_task"
        executing_event = self.build_progress_event(
            doc_kind,
            topic,
            focus,
            "compose",
            user_input=user_input,
            compose_payload=compose_payload,
            research_summary=research_summary,
            job_id=task_id,
        )
        yield f"\0TASK_EVENT:{json.dumps(executing_event, ensure_ascii=False)}\0"
        compose_message_start = len(session.messages)
        final_message = self.complete_pending_office_task(
            session,
            pending_message,
            response_started_at,
            orchestrator=orchestrator,
        )
        yield from self._owner._yield_logged_tool_events(session, compose_message_start)
        session.messages.append(final_message)
        session.status = (
            SessionStatus.ERROR
            if final_message.metadata.get("task_event", {}).get("status") == "failed"
            else SessionStatus.IDLE
        )
        session.touch()
        final_event = final_message.metadata["task_event"]
        yield f"\0TASK_EVENT:{json.dumps(final_event, ensure_ascii=False)}\0"
        yield final_message.content
        yield "\0DONE\0"
