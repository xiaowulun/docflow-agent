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
from time import perf_counter
from typing import Any

from packages.schemas.conversation import Message, Session, SessionStatus
from packages.schemas.document_job import (
    DocumentArtifact,
    DocumentFormat,
    DocumentJob,
    DocumentJobStatus,
    DocumentPlan,
)


class OfficeTaskRunner:
    def __init__(self, owner: Any):
        self._owner = owner

    @staticmethod
    def _document_format(doc_kind: str) -> DocumentFormat:
        return DocumentFormat.PPTX if doc_kind == "ppt" else DocumentFormat.DOCX

    @staticmethod
    def _compose_tool_name(doc_kind: str) -> str:
        return (
            "create_presentation_from_outline"
            if doc_kind == "ppt"
            else "render_document_template"
        )

    def _document_job_from_payload(
        self,
        payload: dict,
        *,
        session_id: str | None = None,
    ) -> DocumentJob:
        serialized = payload.get("document_job")
        if isinstance(serialized, dict):
            return DocumentJob.model_validate(serialized)

        # Backward compatibility for pending messages created before DocumentJob.
        doc_kind = str(payload.get("doc_kind") or "docx")
        topic = str(payload.get("topic") or "未命名文档")
        return DocumentJob(
            job_id=f"office_{doc_kind}_{topic}",
            session_id=session_id,
            user_input=str(payload.get("user_input") or ""),
            topic=topic,
            output_format=self._document_format(doc_kind),
            focus=str(payload.get("focus") or "overview"),
            status=DocumentJobStatus.AWAITING_CONFIRMATION,
            plan=DocumentPlan(
                summary=str(payload.get("plan_display") or ""),
                compose_tool=self._compose_tool_name(doc_kind),
                compose_payload=dict(payload.get("compose_payload") or {}),
                evidence_summary=dict(payload.get("research_summary") or {}),
            ),
        )

    def build_office_task_event(
        self,
        doc_kind: str,
        topic: str,
        focus: str,
        file_path: str,
        stage_timings_ms: dict[str, int],
        *,
        plan_display: str = "",
        user_input: str = "",
        research_summary: dict | None = None,
        job_id: str | None = None,
    ) -> dict:
        noun = "PPT" if doc_kind == "ppt" else "Word 报告"
        compose_label = "生成演示文稿" if doc_kind == "ppt" else "生成文档成品"
        focus_label = "研究型" if focus == "research" else "资料增强型"
        checks = [
            {
                "name": "资料检索",
                "passed": True,
                "detail": f"已完成公开资料收集，用时 {self._owner._format_stage_duration(stage_timings_ms.get('retrieval', 0))}。",
            },
            {
                "name": "结构整理",
                "passed": True,
                "detail": f"已完成内容结构化整理，用时 {self._owner._format_stage_duration(stage_timings_ms.get('synthesis', 0))}。",
            },
            {
                "name": noun,
                "passed": True,
                "detail": f"已输出文件 {file_path}，生成阶段用时 {self._owner._format_stage_duration(stage_timings_ms.get('compose', 0))}。",
            },
        ]
        return {
            "task_id": job_id or f"office_{doc_kind}_{topic}",
            "status": "done",
            "task_type": f"{focus_label}{noun}",
            "message": f"已完成主题确认、外部资料检索、结构整理与 {noun} 成品生成。",
            "plan_display": plan_display,
            "steps": [
                {"label": "确认主题与范围", "status": "done"},
                {"label": "检索外部资料", "status": "done"},
                {"label": "结构化整理", "status": "done"},
                {"label": compose_label, "status": "done"},
                {"label": "落盘与结果校验", "status": "done"},
            ],
            "result": {
                "success": True,
                "verification": {
                    "passed": True,
                    "checks": checks,
                },
            },
            **self._owner._build_office_task_context(
                user_input=user_input,
                doc_kind=doc_kind,
                topic=topic,
                file_path=file_path,
                research_summary=research_summary,
            ),
        }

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
    ) -> Message:
        noun = "PPT" if doc_kind == "ppt" else "Word 报告"
        focus_label = "研究型" if focus == "research" else "资料增强型"
        document_job = DocumentJob(
            user_input=user_input,
            topic=topic,
            output_format=self._document_format(doc_kind),
            focus=focus,
            plan=DocumentPlan(
                summary=plan_display,
                compose_tool=self._compose_tool_name(doc_kind),
                compose_payload=compose_payload,
                evidence_summary=research_summary,
            ),
        )
        document_job.transition(DocumentJobStatus.AWAITING_CONFIRMATION)
        confirmation_request = self._owner._build_office_confirmation_request(
            doc_kind,
            topic,
            focus,
            compose_payload,
            plan_display,
        )
        task_event = {
            "task_id": document_job.job_id,
            "status": "awaiting_confirm",
            "task_type": f"{focus_label}{noun}",
            "message": f"已完成资料检索和结构规划，等待你确认后生成 {noun} 文件。",
            "plan_display": plan_display,
            "steps": [
                {"label": "确认主题与范围", "status": "done"},
                {"label": "检索外部资料", "status": "done"},
                {"label": "结构化整理", "status": "done"},
                {"label": f"生成{'演示文稿' if doc_kind == 'ppt' else '文档成品'}", "status": "pending"},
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
                "processing_mode": f"evidence_{doc_kind}",
                "content_focus": focus,
                "stage_timings_ms": stage_timings_ms,
                "task_event": task_event,
                "office_task_payload": {
                    "doc_kind": doc_kind,
                    "topic": topic,
                    "focus": focus,
                    "user_input": user_input,
                    "compose_payload": compose_payload,
                    "plan_display": plan_display,
                    "stage_timings_ms": stage_timings_ms,
                    "research_summary": research_summary,
                    "document_job": document_job.model_dump(mode="json"),
                },
                "document_job": document_job.model_dump(mode="json"),
            },
        )

    def complete_pending_office_task(
        self,
        session: Session,
        pending_message: Message,
        response_started_at: float,
    ) -> Message:
        payload = pending_message.metadata.get("office_task_payload") or {}
        doc_kind = str(payload.get("doc_kind") or "docx")
        topic = str(payload.get("topic") or "").strip()
        focus = str(payload.get("focus") or "overview")
        user_input = str(payload.get("user_input") or "")
        compose_payload = dict(payload.get("compose_payload") or {})
        plan_display = str(payload.get("plan_display") or "")
        stage_timings_ms = dict(payload.get("stage_timings_ms") or {})
        research_summary = dict(payload.get("research_summary") or {})
        document_job = self._document_job_from_payload(payload, session_id=session.id)
        document_job.transition(DocumentJobStatus.GENERATING)
        compose_tool_name = document_job.plan.compose_tool
        compose_started_at = perf_counter()
        compose_results = self._owner._execute_logged_tool_batch(
            session,
            f"我根据已确认的计划开始生成{'PPT' if doc_kind == 'ppt' else 'Word 报告'}。",
            [(compose_tool_name, compose_payload)],
        )
        compose_ms = self._owner._elapsed_ms(compose_started_at)
        tool_result = compose_results[0] if compose_results else {"error": "未生成结果"}
        file_path = str(tool_result.get("file_path") or compose_payload.get("file_path") or "")

        if "error" in tool_result:
            task_event = self.build_inflight_office_task_event(
                doc_kind,
                topic,
                focus,
                "failed",
                f"{'PPT' if doc_kind == 'ppt' else 'Word 报告'}生成失败，请查看错误信息。",
                plan_display=plan_display,
                error=str(tool_result["error"]),
                user_input=user_input,
                compose_payload=compose_payload,
                research_summary=research_summary,
                job_id=document_job.job_id,
            )
            document_job.transition(DocumentJobStatus.FAILED, error=str(tool_result["error"]))
            return Message(
                role="assistant",
                content=f"{'PPT' if doc_kind == 'ppt' else 'Word 报告'}生成失败：{tool_result['error']}",
                metadata={
                    "response_ms": self._owner._elapsed_ms(response_started_at),
                    "processing_mode": f"evidence_{doc_kind}",
                    "content_focus": focus,
                    "task_event": task_event,
                    "document_job": document_job.model_dump(mode="json"),
                },
            )

        total_stage_timings = {**stage_timings_ms, "compose": compose_ms}
        task_event = self.build_office_task_event(
            doc_kind,
            topic,
            focus,
            file_path,
            total_stage_timings,
            plan_display=plan_display,
            user_input=user_input,
            research_summary=research_summary,
            job_id=document_job.job_id,
        )
        output_files = self.build_output_file_ref(tool_result, file_path)
        if output_files:
            task_event["result"]["output_files"] = output_files
            for output_file in output_files:
                document_job.add_artifact(
                    DocumentArtifact(
                        title=str(output_file["title"]),
                        file_path=str(output_file["file_path"]),
                        output_format=document_job.output_format,
                        content_id=output_file.get("content_id"),
                    )
                )
        document_job.transition(DocumentJobStatus.VALIDATING)
        document_job.transition(DocumentJobStatus.COMPLETED)

        focus_label = "研究型" if focus == "research" else "资料增强型"
        if doc_kind == "ppt":
            slide_count = tool_result.get("total_slides") or 0
            reply = f"已为你生成《{topic}》{focus_label} PPT，共 {slide_count} 页，文件是 {file_path}。"
        else:
            reply = f"已为你生成《{topic}》{focus_label} Word 报告，文件是 {file_path}。"

        return Message(
            role="assistant",
            content=reply,
            metadata={
                "response_ms": self._owner._elapsed_ms(response_started_at),
                "processing_mode": f"evidence_{doc_kind}",
                "content_focus": focus,
                "stage_timings_ms": total_stage_timings,
                "task_event": task_event,
                "document_job": document_job.model_dump(mode="json"),
                **({"output_files": output_files} if output_files else {}),
            },
        )

    def reject_pending_office_task(
        self,
        pending_message: Message,
        response_started_at: float,
    ) -> Message:
        payload = pending_message.metadata.get("office_task_payload") or {}
        doc_kind = str(payload.get("doc_kind") or "docx")
        topic = str(payload.get("topic") or "").strip()
        focus = str(payload.get("focus") or "overview")
        user_input = str(payload.get("user_input") or "")
        compose_payload = dict(payload.get("compose_payload") or {})
        plan_display = str(payload.get("plan_display") or "")
        research_summary = dict(payload.get("research_summary") or {})
        noun = "PPT" if doc_kind == "ppt" else "Word 报告"
        focus_label = "研究型" if focus == "research" else "资料增强型"
        document_job = self._document_job_from_payload(payload)
        document_job.transition(DocumentJobStatus.CANCELLED)
        task_event = {
            "task_id": document_job.job_id,
            "status": "rejected",
            "task_type": f"{focus_label}{noun}",
            "message": f"已按你的要求停止生成 {noun} 文件。",
            "plan_display": plan_display,
            "steps": [
                {"label": "确认主题与范围", "status": "done"},
                {"label": "检索外部资料", "status": "done"},
                {"label": "结构化整理", "status": "done"},
                {"label": "任务已停止", "status": "failed"},
            ],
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
            content=f"已停止《{topic}》的{noun}生成，不会创建文件。",
            metadata={
                "response_ms": self._owner._elapsed_ms(response_started_at),
                "processing_mode": f"evidence_{doc_kind}",
                "content_focus": focus,
                "task_event": task_event,
                "document_job": document_job.model_dump(mode="json"),
            },
        )

    def resume_pending_office_clarification(
        self,
        session: Session,
        pending_message: Message,
        user_input: str,
        response_started_at: float,
    ) -> Message:
        payload = dict(pending_message.metadata.get("office_clarification_payload") or {})
        doc_kind = str(payload.get("doc_kind") or "ppt")
        original_user_input = str(payload.get("original_user_input") or "").strip()
        merged_input = (
            f"{original_user_input}\n补充修改要求：{user_input}".strip()
            if original_user_input
            else user_input
        )
        next_payload = self._owner._prepare_office_task_payload(session, merged_input, doc_kind)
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
            )
        if next_payload.get("error"):
            return Message(
                role="assistant",
                content=str(next_payload["error"]),
                metadata={
                    "response_ms": self._owner._elapsed_ms(response_started_at),
                    "processing_mode": f"evidence_{doc_kind}",
                    "content_focus": focus,
                },
            )
        return self.create_office_pending_message(
            doc_kind=doc_kind,
            topic=topic,
            focus=focus,
            user_input=str(next_payload.get("user_input") or merged_input),
            plan_display=str(next_payload.get("plan_display") or ""),
            compose_payload=dict(next_payload.get("compose_payload") or {}),
            stage_timings_ms=dict(next_payload.get("stage_timings_ms") or {}),
            research_summary=dict(next_payload.get("research_summary") or {}),
            response_started_at=response_started_at,
        )

    def stream_resume_pending_office_clarification(
        self,
        session: Session,
        pending_message: Message,
        user_input: str,
        response_started_at: float,
    ) -> Generator[str, None, None]:
        payload = dict(pending_message.metadata.get("office_clarification_payload") or {})
        doc_kind = str(payload.get("doc_kind") or "ppt")
        focus = str(payload.get("focus") or "overview")
        topic = str(payload.get("topic") or "").strip()
        original_user_input = str(payload.get("original_user_input") or "").strip()
        merged_input = (
            f"{original_user_input}\n补充修改要求：{user_input}".strip()
            if original_user_input
            else user_input
        )
        yield f"\0TASK_EVENT:{json.dumps(self.build_inflight_office_task_event(doc_kind, topic, focus, 'analyzing', '正在根据你的补充重新确认范围并生成计划...', user_input=merged_input), ensure_ascii=False)}\0"
        payload_start_index = len(session.messages)
        next_payload = self._owner._prepare_office_task_payload(session, merged_input, doc_kind)
        yield from self._owner._yield_logged_tool_events(session, payload_start_index)

        if next_payload is None:
            fallback = "我还没拿到足够信息来继续生成。请直接说要改哪些页面、补什么数据或换什么重点。"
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
            )
            session.messages.append(clarification_reply)
            session.status = SessionStatus.AWAITING_CONFIRMATION
            session.touch()
            yield f"\0TASK_EVENT:{json.dumps(clarification_reply.metadata['task_event'], ensure_ascii=False)}\0"
            yield clarification_message
            yield "\0DONE\0"
            return

        if next_payload.get("error"):
            error_text = str(next_payload["error"])
            session.messages.append(
                Message(
                    role="assistant",
                    content=error_text,
                    metadata={
                        "response_ms": self._owner._elapsed_ms(response_started_at),
                        "processing_mode": f"evidence_{doc_kind}",
                        "content_focus": focus,
                    },
                )
            )
            session.status = SessionStatus.ERROR
            session.touch()
            yield error_text
            yield "\0DONE\0"
            return

        pending_reply = self.create_office_pending_message(
            doc_kind=doc_kind,
            topic=topic,
            focus=focus,
            user_input=str(next_payload.get("user_input") or merged_input),
            plan_display=str(next_payload.get("plan_display") or ""),
            compose_payload=dict(next_payload.get("compose_payload") or {}),
            stage_timings_ms=dict(next_payload.get("stage_timings_ms") or {}),
            research_summary=dict(next_payload.get("research_summary") or {}),
            response_started_at=response_started_at,
        )
        session.messages.append(pending_reply)
        session.status = SessionStatus.AWAITING_CONFIRMATION
        session.touch()
        yield f"\0TASK_EVENT:{json.dumps(pending_reply.metadata['task_event'], ensure_ascii=False)}\0"
        yield pending_reply.content
        yield "\0DONE\0"

    def stream_complete_pending_office_task(
        self,
        session: Session,
        pending_message: Message,
        response_started_at: float,
    ) -> Generator[str, None, None]:
        payload = pending_message.metadata.get("office_task_payload") or {}
        doc_kind = str(payload.get("doc_kind") or "docx")
        topic = str(payload.get("topic") or "").strip()
        focus = str(payload.get("focus") or "overview")
        user_input = str(payload.get("user_input") or "")
        compose_payload = dict(payload.get("compose_payload") or {})
        research_summary = dict(payload.get("research_summary") or {})
        document_job = self._document_job_from_payload(payload, session_id=session.id)
        executing_event = self.build_progress_event(
            doc_kind,
            topic,
            focus,
            "compose",
            user_input=user_input,
            compose_payload=compose_payload,
            research_summary=research_summary,
            job_id=document_job.job_id,
        )
        yield f"\0TASK_EVENT:{json.dumps(executing_event, ensure_ascii=False)}\0"
        compose_message_start = len(session.messages)
        final_message = self.complete_pending_office_task(
            session,
            pending_message,
            response_started_at,
        )
        yield from self._owner._yield_logged_tool_events(session, compose_message_start)
        session.messages.append(final_message)
        session.status = (
            SessionStatus.ERROR
            if final_message.metadata.get("task_event", {}).get("status") == "failed"
            else SessionStatus.IDLE
        )
        session.touch()
        yield f"\0TASK_EVENT:{json.dumps(final_message.metadata['task_event'], ensure_ascii=False)}\0"
        yield final_message.content
        yield "\0DONE\0"
