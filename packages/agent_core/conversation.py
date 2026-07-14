"""
ConversationAgent - 对话型 Agent

这是 agent 的核心：一个 think → act → observe 的对话循环。
与旧的 planner（只调一次 LLM 生成静态计划）不同，这里：
1. 把用户消息加入历史，调 LLM
2. LLM 如果返回 tool_call → 执行工具，把结果作为 tool 消息喂回历史
3. 再调 LLM，让它基于工具结果生成最终回复
4. 循环直到 LLM 不再调用工具（返回纯文本），即完成

这就是你学的 ReAct 的受控版本：有工具调用闭环，但单轮内收敛（不无限循环）。
"""

import json
import re
from collections.abc import Generator
from time import perf_counter
from uuid import uuid4

from openai import OpenAI

from config import settings
from packages.agent_core.office_request_resolver import OfficeRequestResolver
from packages.agent_core.office_task_runner import OfficeTaskRunner
from packages.agent_core.tools import BUILTIN_TOOLS, get_tool_func
from packages.agent_core.tools.builtin import (
    reset_current_session_id,
    set_current_session_id,
)
from packages.schemas.conversation import (
    Message,
    Session,
    SessionStatus,
    ToolCallInfo,
    ToolInfo,
)
from packages.schemas.document_job import (
    DocumentArtifact,
    DocumentFormat,
    DocumentJob,
    DocumentJobStatus,
    DocumentPlan,
)

FILE_WRITE_TOOLS = {
    "save_content",
    "render_document_template",
    "create_presentation_from_outline",
    "create_docx",
    "create_xlsx",
    "create_pptx",
    "set_docx",
    "set_xlsx",
    "set_pptx",
    "add_docx",
    "add_xlsx",
    "add_pptx",
    "remove_docx",
    "remove_xlsx",
    "remove_pptx",
    "merge_document",
    "move_docx",
    "move_xlsx",
    "move_pptx",
    "swap_docx",
    "swap_xlsx",
    "swap_pptx",
    "batch_docx",
    "batch_xlsx",
    "batch_pptx",
    "import_xlsx",
}
APPROVE_WORDS = {
    "确认",
    "继续",
    "执行",
    "开始",
    "同意",
    "好的",
    "可以",
    "approve",
    "yes",
    "ok",
    "y",
}
REJECT_WORDS = {"拒绝", "取消", "停止", "不要", "reject", "no", "n"}


class ConversationAgent:
    """对话型 Agent

    使用方式：
        agent = ConversationAgent()
        agent.init_session(session)
        reply = agent.chat(session, "现在几点？")
    """

    def __init__(self):
        self.client = OpenAI(
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url,
            timeout=60,
        )
        self.model = settings.llm_model
        self.max_context_tokens = 60000
        self._office_resolver = OfficeRequestResolver(self)
        self._office_runner = OfficeTaskRunner(self)

    def get_available_tools(self) -> list[ToolInfo]:
        """返回可用工具的展示信息"""
        return [
            ToolInfo(
                name=t["function"]["name"],
                description=t["function"]["description"],
            )
            for t in BUILTIN_TOOLS
        ]

    def chat(self, session: Session, user_input: str) -> str:
        """
        处理一轮用户输入，返回 assistant 的最终文本回复。

        内部会执行完整的 think → act → observe 循环，
        所有中间步骤（tool_call、tool 结果）都记录到 session.messages。

        Args:
            session: 会话对象（会被修改：追加消息、更新状态）
            user_input: 用户输入文本

        Returns:
            assistant 的最终回复文本
        """
        response_started_at = perf_counter()
        pending_reply = self._complete_pending_file_write(session, user_input, response_started_at)
        if pending_reply is not None:
            return pending_reply[0]
        session.messages.append(Message(role="user", content=user_input))

        if session.title == "新会话" and len(session.messages) == 1:
            session.title = user_input[:20] + ("..." if len(user_input) > 20 else "")

        session.status = SessionStatus.THINKING
        session.touch()

        max_iterations = 5
        final_reply = ""
        changed_content = False
        saved_content = False

        for _ in range(max_iterations):
            api_messages = self._build_api_messages(session)

            response = self.client.chat.completions.create(
                model=self.model,
                messages=api_messages,
                tools=BUILTIN_TOOLS,
                temperature=0.3,
            )

            choice = response.choices[0]
            assistant_msg = choice.message

            if assistant_msg.tool_calls:
                tool_call_infos = []

                for tc in assistant_msg.tool_calls:
                    tool_name = tc.function.name
                    try:
                        arguments = json.loads(tc.function.arguments)
                    except Exception:
                        arguments = {}

                    tool_call_infos.append(
                        ToolCallInfo(id=tc.id, name=tool_name, arguments=arguments)
                    )

                pending_calls = [call for call in tool_call_infos if call.name in FILE_WRITE_TOOLS]
                if pending_calls:
                    final_reply = self._request_file_write_confirmation(
                        session, pending_calls, response_started_at
                    )
                    break

                session.messages.append(
                    Message(
                        role="assistant",
                        content=self._sanitize_assistant_text(assistant_msg.content or ""),
                        tool_calls=tool_call_infos,
                    )
                )
                session.status = SessionStatus.CALLING_TOOL
                session.touch()

                for tc in assistant_msg.tool_calls:
                    tool_name = tc.function.name
                    try:
                        arguments = json.loads(tc.function.arguments)
                    except Exception:
                        arguments = {}

                    tool_func = get_tool_func(tool_name)
                    if tool_func is None:
                        tool_result = {"error": f"未知工具: {tool_name}"}
                    else:
                        if tool_name == "save_content":
                            session.status = SessionStatus.SAVING
                            session.touch()
                        # 检查必需参数
                        if tool_name == "render_document_template" and not arguments.get("template_id"):
                            tool_result = {"error": "render_document_template 缺少必需参数 template_id，请提供正确的参数"}
                        elif tool_name == "render_document_template" and not arguments.get("data"):
                            tool_result = {"error": "render_document_template 缺少必需参数 data，请提供正确的参数"}
                        else:
                            token = set_current_session_id(session.id)
                            try:
                                tool_result = tool_func(**arguments)
                            except Exception as e:
                                tool_result = {"error": f"工具执行失败: {e}"}
                            finally:
                                reset_current_session_id(token)

                    if (
                        tool_name in {"write_content", "edit_content"}
                        and "error" not in tool_result
                    ):
                        changed_content = True
                    if tool_name == "save_content" and "error" not in tool_result:
                        saved_content = True

                    session.messages.append(
                        Message(
                            role="tool",
                            content=json.dumps(tool_result, ensure_ascii=False),
                            tool_name=tool_name,
                            tool_call_id=tc.id,
                        )
                    )

                session.status = SessionStatus.THINKING
                session.touch()
                continue

            final_reply = self._sanitize_assistant_text(assistant_msg.content or "")
            session.messages.append(
                Message(
                    role="assistant",
                    content=final_reply,
                    metadata={"response_ms": _elapsed_ms(response_started_at)},
                )
            )
            break
        else:
            if not final_reply:
                final_reply = "抱歉，处理步骤过多未能完成，请尝试简化需求或分步操作。"
                session.messages.append(Message(role="assistant", content=final_reply))

        if session.status == SessionStatus.AWAITING_CONFIRMATION:
            pass
        elif changed_content and not saved_content:
            session.status = SessionStatus.AWAITING_CONFIRMATION
        else:
            session.status = SessionStatus.IDLE
        session.touch()

        return final_reply

    def chat_stream(
        self,
        session: Session,
        user_input: str,
        file_context: str = "",
        file_ids: list[str] = None,
        file_info: list[dict] = None,
    ) -> Generator[str, None, None]:
        """
        流式版本：yield 每个文本块，供 SSE 使用。
        工具调用过程通过特殊事件通知前端。
        """
        response_started_at = perf_counter()
        pending_reply = self._complete_pending_file_write(session, user_input, response_started_at)
        if pending_reply is not None:
            reply, results = pending_reply
            for name, result in results:
                yield f"\0TOOL_CALL_START:{json.dumps([name], ensure_ascii=False)}\0"
                yield f"\0TOOL_RESULT:{name}:{json.dumps(result, ensure_ascii=False)}\0"
            result_msg = session.messages[-1]
            result_te = (result_msg.metadata or {}).get("task_event")
            if result_te:
                yield f"\0TASK_EVENT:{json.dumps(result_te, ensure_ascii=False)}\0"
            if reply:
                yield reply
            yield "\0DONE\0"
            return
        # 存储用户原始消息（不包含文件内容，但记录文件信息）
        user_msg = Message(role="user", content=user_input)
        if file_info:
            user_msg.metadata = {"files": file_info}
        session.messages.append(user_msg)

        # 设置会话标题（使用用户的第一条消息）
        if session.title == "新会话" and len(session.messages) == 1:
            session.title = user_input[:20] + ("..." if len(user_input) > 20 else "")

        session.status = SessionStatus.THINKING
        session.touch()

        max_iterations = 5
        changed_content = False
        saved_content = False

        for _ in range(max_iterations):
            api_messages = self._build_api_messages(session)

            # 如果有文件内容,作为系统上下文追加到第一条用户消息前
            if file_context and _ == 0:
                # 找到第一条用户消息的位置
                for i, msg in enumerate(api_messages):
                    if msg["role"] == "user":
                        api_messages.insert(
                            i, {"role": "system", "content": f"用户上传的文件内容:\n{file_context}"}
                        )
                        break

            response = self.client.chat.completions.create(
                model=self.model,
                messages=api_messages,
                tools=BUILTIN_TOOLS,
                temperature=0.3,
                stream=True,
            )

            # 收集流式响应
            content_chunks = []
            tool_calls_data = {}  # id -> {name, arguments}

            for chunk in response:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta

                # 处理工具调用
                if delta.tool_calls:
                    for tc in delta.tool_calls:
                        idx = tc.index
                        if idx not in tool_calls_data:
                            tool_calls_data[idx] = {"id": tc.id, "name": "", "arguments": ""}
                        if tc.id:
                            tool_calls_data[idx]["id"] = tc.id
                        if tc.function:
                            if tc.function.name:
                                tool_calls_data[idx]["name"] = tc.function.name
                            if tc.function.arguments:
                                tool_calls_data[idx]["arguments"] += tc.function.arguments

                # 收集文本，完成后统一清理 Markdown 再输出，避免页面出现原始标记。
                if delta.content:
                    content_chunks.append(delta.content)

            # 如果有工具调用
            if tool_calls_data:
                tool_call_infos = []
                for idx in sorted(tool_calls_data.keys()):
                    data = tool_calls_data[idx]
                    try:
                        arguments = json.loads(data["arguments"])
                    except Exception:
                        arguments = {}
                    tool_call_infos.append(
                        ToolCallInfo(
                            id=data["id"],
                            name=data["name"],
                            arguments=arguments,
                        )
                    )

                pending_calls = [call for call in tool_call_infos if call.name in FILE_WRITE_TOOLS]
                if pending_calls:
                    final_content = self._request_file_write_confirmation(
                        session,
                        pending_calls,
                        response_started_at,
                    )
                    # 发送 task_event 给前端以渲染确认按钮
                    pending_msg = session.messages[-1]
                    te = (pending_msg.metadata or {}).get("task_event")
                    if te:
                        yield f"\0TASK_EVENT:{json.dumps(te, ensure_ascii=False)}\0"
                    if final_content:
                        yield final_content
                    break

                session.messages.append(
                    Message(
                        role="assistant",
                        content=self._sanitize_assistant_text("".join(content_chunks)),
                        tool_calls=tool_call_infos,
                    )
                )

                # 通知前端工具调用开始
                yield f"\0TOOL_CALL_START:{json.dumps([tc.name for tc in tool_call_infos])}\0"

                session.status = SessionStatus.CALLING_TOOL
                session.touch()

                # 执行工具
                for tc_info in tool_call_infos:
                    tool_func = get_tool_func(tc_info.name)
                    if tool_func is None:
                        tool_result = {"error": f"未知工具: {tc_info.name}"}
                    else:
                        if tc_info.name == "save_content":
                            session.status = SessionStatus.SAVING
                            session.touch()
                        # 检查必需参数
                        if tc_info.name == "render_document_template" and not tc_info.arguments.get("template_id"):
                            tool_result = {"error": "render_document_template 缺少必需参数 template_id，请提供正确的参数"}
                        elif tc_info.name == "render_document_template" and not tc_info.arguments.get("data"):
                            tool_result = {"error": "render_document_template 缺少必需参数 data，请提供正确的参数"}
                        else:
                            token = set_current_session_id(session.id)
                            try:
                                tool_result = tool_func(**tc_info.arguments)
                            except Exception as e:
                                tool_result = {"error": f"工具执行失败: {e}"}
                            finally:
                                reset_current_session_id(token)

                    if (
                        tc_info.name in {"write_content", "edit_content"}
                        and "error" not in tool_result
                    ):
                        changed_content = True
                    if tc_info.name == "save_content" and "error" not in tool_result:
                        saved_content = True

                    session.messages.append(
                        Message(
                            role="tool",
                            content=json.dumps(tool_result, ensure_ascii=False),
                            tool_name=tc_info.name,
                            tool_call_id=tc_info.id,
                        )
                    )

                    # 通知前端工具结果
                    serialized_result = json.dumps(tool_result, ensure_ascii=False)
                    yield f"\0TOOL_RESULT:{tc_info.name}:{serialized_result}\0"

                session.status = SessionStatus.THINKING
                session.touch()
                continue

            # 没有工具调用，完成
            final_content = self._sanitize_assistant_text("".join(content_chunks))
            session.messages.append(
                Message(
                    role="assistant",
                    content=final_content,
                    metadata={"response_ms": _elapsed_ms(response_started_at)},
                )
            )
            if final_content:
                yield final_content
            break
        else:
            if not content_chunks:
                fallback = "抱歉，处理步骤过多未能完成，请尝试简化需求或分步操作。"
                session.messages.append(Message(role="assistant", content=fallback))
                yield fallback

        if session.status == SessionStatus.AWAITING_CONFIRMATION:
            pass
        elif changed_content and not saved_content:
            session.status = SessionStatus.AWAITING_CONFIRMATION
        else:
            session.status = SessionStatus.IDLE
        session.touch()

        # 结束标记
        yield "\0DONE\0"

    def _request_file_write_confirmation(
        self,
        session: Session,
        tool_calls: list[ToolCallInfo],
        response_started_at: float,
    ) -> str:
        """Persist a write intent, but never let a tool create a file before consent."""
        pending = {
            "tool_calls": [
                {"id": call.id, "name": call.name, "arguments": call.arguments}
                for call in tool_calls
            ],
        }
        document_job = self._document_job_for_file_write(pending["tool_calls"])
        document_job.transition(DocumentJobStatus.AWAITING_CONFIRMATION)
        pending["document_job"] = document_job.model_dump(mode="json")
        task_id = document_job.job_id
        description = _describe_file_write(tool_calls)
        preview = _build_content_preview(tool_calls)
        reply = f"内容已准备好，{description}。请回复“确认”后写入文件。"
        session.messages.append(
            Message(
                role="assistant",
                content=reply,
                metadata={
                    "pending_file_write": pending,
                    "document_job": document_job.model_dump(mode="json"),
                    "response_ms": _elapsed_ms(response_started_at),
                    "task_event": {
                        "task_id": task_id,
                        "status": "awaiting_confirm",
                        "task_type": "文件写入",
                        "plan_display": preview,
                        "confirmation_request": {
                            "kind": "plan_review",
                            "stage": "planned",
                            "message": f"即将{description}，确认后写入文件。",
                            "blocking": True,
                            "options": ["approve", "reject"],
                        },
                        "message": None,
                        "error": None,
                        "result": None,
                    },
                },
            )
        )
        session.status = SessionStatus.AWAITING_CONFIRMATION
        session.touch()
        return reply

    @staticmethod
    def _document_format_for_file_write(raw_calls: list[dict]) -> DocumentFormat:
        first_call = raw_calls[0] if raw_calls else {}
        name = str(first_call.get("name") or "")
        arguments = first_call.get("arguments") or {}
        if name == "create_presentation_from_outline" or name.endswith("pptx"):
            return DocumentFormat.PPTX
        if name.endswith("xlsx") or str(arguments.get("format") or "").lower() == "xlsx":
            return DocumentFormat.XLSX
        if str(arguments.get("format") or "").lower() == "pdf":
            return DocumentFormat.PDF
        return DocumentFormat.DOCX

    def _document_job_for_file_write(self, raw_calls: list[dict]) -> DocumentJob:
        first_call = raw_calls[0] if raw_calls else {}
        arguments = first_call.get("arguments") or {}
        data = arguments.get("data") if isinstance(arguments.get("data"), dict) else {}
        title = str(
            data.get("title")
            or arguments.get("title")
            or arguments.get("filename")
            or "未命名文档"
        ).strip()
        return DocumentJob(
            topic=title or "未命名文档",
            output_format=self._document_format_for_file_write(raw_calls),
            plan=DocumentPlan(
                summary=_build_content_preview(
                    [
                        ToolCallInfo(
                            id=str(call.get("id") or ""),
                            name=str(call.get("name") or ""),
                            arguments=dict(call.get("arguments") or {}),
                        )
                        for call in raw_calls
                    ]
                ),
                compose_tool=str(first_call.get("name") or "file_write"),
                compose_payload={"tool_calls": raw_calls},
            ),
        )

    def _document_job_from_pending_file_write(self, pending: dict) -> DocumentJob:
        serialized = pending.get("document_job")
        if isinstance(serialized, dict):
            return DocumentJob.model_validate(serialized)
        job = self._document_job_for_file_write(list(pending.get("tool_calls") or []))
        job.transition(DocumentJobStatus.AWAITING_CONFIRMATION)
        return job

    def _complete_pending_file_write(
        self,
        session: Session,
        user_input: str,
        response_started_at: float,
    ) -> tuple[str, list[tuple[str, dict]]] | None:
        """Execute a previously approved write intent without asking the model to re-plan it."""
        pending_message = next(
            (
                message
                for message in reversed(session.messages)
                if (message.metadata or {}).get("pending_file_write")
            ),
            None,
        )
        if pending_message is None:
            return None

        pending = (pending_message.metadata or {}).get("pending_file_write") or {}
        document_job = self._document_job_from_pending_file_write(pending)
        original_task_id = document_job.job_id

        intent = _parse_confirmation_intent(user_input)
        session.messages.append(Message(role="user", content=user_input))
        if intent is None:
            reply = '文件尚未写入。请回复"确认"写入文件，或回复"取消"。'
            session.messages.append(
                Message(
                    role="assistant",
                    content=reply,
                    metadata={"response_ms": _elapsed_ms(response_started_at)},
                )
            )
            session.status = SessionStatus.AWAITING_CONFIRMATION
            session.touch()
            return reply, []
        if intent is False:
            reply = "已取消，本次没有写入任何文件。"
            pending_message.metadata["pending_file_write"] = {}
            document_job.transition(DocumentJobStatus.CANCELLED)
            session.messages.append(
                Message(
                    role="assistant",
                    content=reply,
                    metadata={
                        "response_ms": _elapsed_ms(response_started_at),
                        "task_event": {
                            "task_id": original_task_id,
                            "status": "rejected",
                            "task_type": "文件写入",
                            "message": "已取消文件写入。",
                        },
                        "document_job": document_job.model_dump(mode="json"),
                    },
                )
            )
            session.status = SessionStatus.IDLE
            session.touch()
            return reply, []

        raw_calls = list(pending.get("tool_calls") or [])
        pending_message.metadata["pending_file_write"] = {}
        document_job.transition(DocumentJobStatus.GENERATING)
        results: list[tuple[str, dict]] = []
        for raw_call in raw_calls:
            name = str(raw_call.get("name") or "")
            arguments = raw_call.get("arguments") or {}
            tool_func = get_tool_func(name)
            if tool_func is None:
                result = {"error": f"未知工具: {name}"}
            else:
                token = set_current_session_id(session.id)
                try:
                    result = tool_func(**arguments)
                except Exception as exc:
                    result = {"error": f"工具执行失败: {exc}"}
                finally:
                    reset_current_session_id(token)
            results.append((name, result))
            session.messages.append(
                Message(
                    role="tool",
                    content=json.dumps(result, ensure_ascii=False),
                    tool_name=name,
                    tool_call_id=str(raw_call.get("id") or ""),
                )
            )

        errors = [result.get("error") for _, result in results if result.get("error")]
        if errors:
            reply = f"文件写入失败：{errors[0]}"
            document_job.transition(DocumentJobStatus.FAILED, error=str(errors[0]))
            result_task_event = {
                "task_id": original_task_id,
                "status": "failed",
                "task_type": "文件写入",
                "message": reply,
                "error": errors[0],
            }
            session.status = SessionStatus.ERROR
        else:
            output_paths = [
                str(result.get("file_path")) for _, result in results if result.get("file_path")
            ]
            reply = "文件已生成并保存。"
            if output_paths:
                reply = f"文件已生成并保存：{output_paths[-1]}"
            for _name, result in results:
                file_path = str(result.get("file_path") or "").strip()
                if not file_path:
                    continue
                output_format = str(result.get("format") or "").lower()
                try:
                    artifact_format = DocumentFormat(output_format)
                except ValueError:
                    artifact_format = document_job.output_format
                document_job.add_artifact(
                    DocumentArtifact(
                        title=str(result.get("title") or file_path.rsplit("/", 1)[-1].rsplit(".", 1)[0]),
                        file_path=file_path,
                        output_format=artifact_format,
                        content_id=result.get("content_id") or result.get("id"),
                    )
                )
            document_job.transition(DocumentJobStatus.VALIDATING)
            document_job.transition(DocumentJobStatus.COMPLETED)
            output_files = [
                {
                    "content_id": artifact.content_id,
                    "title": artifact.title,
                    "file_path": artifact.file_path,
                    "output_format": artifact.output_format.value,
                }
                for artifact in document_job.artifacts
            ]
            result_task_event = {
                "task_id": original_task_id,
                "status": "done",
                "task_type": "文件写入",
                "message": reply,
                "result": {
                    "file_path": output_paths[-1],
                    "output_files": output_files,
                }
                if output_paths
                else None,
            }
            session.status = SessionStatus.IDLE
        session.messages.append(
            Message(
                role="assistant",
                content=reply,
                metadata={
                    "response_ms": _elapsed_ms(response_started_at),
                    "task_event": result_task_event,
                    "document_job": document_job.model_dump(mode="json"),
                },
            )
        )
        session.touch()
        return reply, results

    @staticmethod
    def _estimate_tokens(text: str) -> int:
        if not text:
            return 0
        return max(1, int(len(text) / 1.5))

    def _estimate_message_tokens(self, msg: Message) -> int:
        tokens = self._estimate_tokens(msg.content)
        for tc in msg.tool_calls:
            tokens += self._estimate_tokens(tc.name)
            tokens += self._estimate_tokens(_json_dumps(tc.arguments))
        return tokens + 4

    def _summarize_old_messages(self, session: Session, old_messages: list[Message]) -> str:
        if not old_messages:
            return ""
        lines = []
        for m in old_messages:
            if m.role == "user":
                lines.append(f"用户: {m.content[:200]}")
            elif m.role == "assistant" and m.content:
                lines.append(f"助手: {m.content[:200]}")
            elif m.role == "tool":
                lines.append(f"工具({m.tool_name}): {m.content[:100]}")
        conversation_text = "\n".join(lines)

        try:
            resp = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "用中文将以下对话历史压缩为简短摘要，保留关键信息：用户意图、"
                            "重要决策、已生成的文件名和路径。不超过 500 字。"
                        ),
                    },
                    {"role": "user", "content": conversation_text},
                ],
                temperature=0.2,
                max_tokens=600,
            )
            return resp.choices[0].message.content or ""
        except Exception:
            return "\n".join(lines[:10])

    def _build_api_messages(self, session: Session) -> list[dict]:
        """
        把 session.messages 转换成 OpenAI API 需要的格式。
        实现滑动窗口：最近消息保留完整内容，更早的消息压缩为摘要。
        """
        system_prompt = self._build_system_prompt()
        system_tokens = self._estimate_tokens(system_prompt)
        budget = getattr(self, "max_context_tokens", 60000) - system_tokens

        messages = session.messages
        total_count = len(messages)

        # 从最新消息向前累计 token，找到可以完整保留的边界
        window_tokens = 0
        window_start = total_count
        for i in range(total_count - 1, -1, -1):
            msg_tokens = self._estimate_message_tokens(messages[i])
            if window_tokens + msg_tokens > int(budget * 0.7):
                break
            window_tokens += msg_tokens
            window_start = i

        # 确保不在 tool 消息链中间截断（assistant+tool_calls 后面必须跟 tool 结果）
        while window_start > 0 and messages[window_start].role == "tool":
            window_start -= 1

        api_messages: list[dict] = [{"role": "system", "content": system_prompt}]

        # 生成或复用早期消息摘要
        if window_start > 0:
            old_messages = messages[:window_start]
            if session.context_summary and session.context_summary_up_to >= window_start:
                summary = session.context_summary
            else:
                summary = self._summarize_old_messages(session, old_messages)
                session.context_summary = summary
                session.context_summary_up_to = window_start
            if summary:
                api_messages.append(
                    {"role": "system", "content": f"以下是之前对话的摘要：\n{summary}"}
                )

        # 完整保留滑动窗口内的消息
        for m in messages[window_start:]:
            if m.role == "user":
                api_messages.append({"role": "user", "content": m.content})
            elif m.role == "assistant":
                if m.tool_calls:
                    api_messages.append(
                        {
                            "role": "assistant",
                            "content": m.content or None,
                            "tool_calls": [
                                {
                                    "id": tc.id or f"call_{i}",
                                    "type": "function",
                                    "function": {
                                        "name": tc.name,
                                        "arguments": _json_dumps(tc.arguments),
                                    },
                                }
                                for i, tc in enumerate(m.tool_calls)
                            ],
                        }
                    )
                else:
                    api_messages.append({"role": "assistant", "content": m.content})
            elif m.role == "tool":
                api_messages.append(
                    {
                        "role": "tool",
                        "content": m.content,
                        "tool_call_id": m.tool_call_id or "",
                    }
                )

        return api_messages

    def _build_system_prompt(self) -> str:
        return "\n".join(
            [
                "你是 DocFlow，一名面向交付的文档助手。",
                "你能聊天、维护上下文，并通过工具管理当前会话内的内容草稿。",
                "遇到实时资讯、新闻、价格、天气等问题时，使用 web_search 获取最新信息。",
                "生成报告、Word、PPT、PDF、方案或调研时，先用 web_search 检索可信来源。",
                "内容只能使用检索结果或用户资料支持的事实、数据和结论。",
                "检索结果默认仅用于支撑内容，不展示引用、链接、来源列表或参考文献。",
                "只有用户明确要求引用、出处、来源或参考文献时才展示它们。",
                "检索失败或来源不足时，说明缺少依据；不得编造数据或空泛替代。",
                "用户要求 Word、PPT、PDF 或其他文件时，先完成内容和大纲；"
                "在任何文件写入前必须请用户确认。",
                "需要标准 Word 成品时，先调用 list_document_templates，"
                "再用 render_document_template 生成项目内置模板文件。",
                "生成 PPT 时，不使用静态 PPT 模板：先组织完整 SlideSpec，"
                "再用 create_presentation_from_outline 由 OfficeCLI 动态排版。",
                "list_document_templates 返回的是 Word 模板 ID，不是文件路径；"
                "生成后仅使用工具返回的 file_path 操作成品。",
                "当用户要求 3 页以上 PPT 时，先完成所有内容页大纲，"
                "再一次调用 create_presentation_from_outline。",
                "不要逐页试探性调用 view_pptx、get_pptx 或 add_pptx；封面由动态引擎自动生成。",
                "用户要求 12–15 页时，slides 提供 11–14 页内容大纲；"
                "工具会自动增加 1 页封面并强制校验页数。页面应按内容选择 layout，"
                "可选 corporate（商务蓝）、technology（科技紫）、creative（活力橙）、"
                "academic（学术绿）、minimal（极简灰）；连续三页不得同版式。",
                "模板文件必须直接交付到 create_files；不要把模板路径或 OfficeCLI 细节展示给用户。",
                "不要默认保存为 Markdown；准备调用任何写文件工具时，系统会要求用户确认。",
                "未指定文件格式的新内容，先生成完整正文，再调用 write_content 写入草稿。",
                "查看已有内容时，优先使用 list_contents 或 read_content。",
                "修改已有内容时，先读取原文，再生成完整更新正文并调用 edit_content。",
                "最终回复必须是纯文本，不要使用 Markdown 标题、加粗、代码标记、分隔线或表格。",
                "文件路径直接写成普通文本，例如：文件路径：/绝对路径/文件.docx。",
                "write_content 参数可以用 # 表达文档层级；系统会转换为原生文档标题。",
                "除非用户要求内部细节，否则不要提及工具名称或技术实现。",
                "工具调用失败时，告知用户原因并建议替代方案，不要静默重试相同操作。",
            ]
        )

    def _office_request_resolver(self) -> OfficeRequestResolver:
        resolver = getattr(self, "_office_resolver", None)
        if resolver is None:
            resolver = OfficeRequestResolver(self)
            self._office_resolver = resolver
        return resolver

    def _office_task_runner(self) -> OfficeTaskRunner:
        runner = getattr(self, "_office_runner", None)
        if runner is None:
            runner = OfficeTaskRunner(self)
            self._office_runner = runner
        return runner

    def _is_placeholder_topic(self, topic: str) -> bool:
        return self._office_request_resolver().is_placeholder_topic(topic)

    def _extract_direct_ppt_topic(self, user_input: str) -> str | None:
        return self._office_request_resolver().extract_direct_ppt_topic(user_input)

    def _extract_direct_docx_topic(self, user_input: str) -> str | None:
        return self._office_request_resolver().extract_direct_docx_topic(user_input)

    def _analyze_office_request(self, user_input: str, doc_kind: str) -> dict | None:
        return self._office_request_resolver().analyze_office_request(user_input, doc_kind)

    def _resolve_direct_document_request(
        self,
        session: Session,
        user_input: str,
    ) -> tuple[str | None, dict | None]:
        return self._office_request_resolver().resolve_direct_document_request(
            session,
            user_input,
        )

    def _user_references_previous_research(self, user_input: str) -> bool:
        return self._office_request_resolver().user_references_previous_research(user_input)

    def _infer_office_focus(self, user_input: str) -> str:
        return "research" if self._is_research_request(user_input) else "overview"

    def _is_research_request(self, user_input: str) -> bool:
        return bool(re.search(r"(调研|研究|深度|报告|白皮书|竞品|市场分析)", user_input or ""))

    def _clean_research_topic(self, topic: str) -> str:
        cleaned = self._office_request_resolver().clean_presentation_topic(topic)
        cleaned = re.sub(r"(调研|研究报告|调研报告|白皮书|报告)$", "", cleaned).strip(" ，。,:：")
        return cleaned

    def _infer_topic_with_llm(
        self,
        user_input: str,
        *,
        doc_kind: str = "ppt",
        research: bool = False,
    ) -> str | None:
        # Keep direct document routing deterministic. The full LLM loop can still handle
        # non-document chat after this resolver declines the request.
        text = str(user_input or "")
        cleaned = re.sub(r"^(我现在|我想|想|准备|打算|帮我|请|麻烦你)", "", text)
        cleaned = re.sub(r"(做|制作|生成|创建|写|整理)(一个|一份|个|版)?", "", cleaned)
        cleaned = re.sub(
            r"(ppt|PPT|幻灯片|powerpoint|word|Word|WORD|docx|Docx|pdf|文档|报告)",
            "",
            cleaned,
        )
        cleaned = cleaned.strip(" ，。,:：")
        if research:
            return self._clean_research_topic(cleaned)
        return self._office_request_resolver().finalize_topic_candidate(cleaned)

    def _build_office_clarification_message(
        self,
        user_input: str,
        topic: str,
        doc_kind: str,
    ) -> str:
        has_regen_signal = re.search(r"(有问题|不对|重做|重新生成|重生成)", user_input or "")
        if has_regen_signal and not self._has_revision_detail(user_input):
            noun = "PPT" if doc_kind == "ppt" else "Word 文档"
            return (
                f"收到，你说当前版本《{topic}》有问题。具体要改哪些？"
                f"比如页数、结构、数据、风格或某一页内容。确认后我再生成新的{noun}。"
            )
        return ""

    def _has_revision_detail(self, user_input: str) -> bool:
        return bool(
            re.search(
                r"(第\d+页|页面|页数|补|换|删|增加|减少|数据|图表|排版|颜色|风格|结构|目录|结尾|封面|具体)",
                user_input or "",
            )
        )

    def _prepare_office_task_payload(
        self,
        session: Session,
        user_input: str,
        doc_kind: str,
    ) -> dict | None:
        context = self._office_request_resolver().resolve_office_request_context(
            session,
            user_input,
            doc_kind,
        )
        if context is None:
            return None
        topic = str(context.get("topic") or "").strip()
        focus = str(context.get("focus") or "overview")
        clarification_message = str(context.get("clarification_message") or "").strip()
        if clarification_message:
            return {
                "topic": topic,
                "focus": focus,
                "clarification_message": clarification_message,
            }

        retrieval_started_at = perf_counter()
        artifact = context.get("research_artifact")
        if artifact is not None:
            source_packets = list(getattr(artifact, "source_packets", []) or [])
            queries = list(getattr(artifact, "queries", []) or [])
            reused = True
        else:
            source_packets = self._search_office_sources(
                session,
                topic,
                user_input,
                doc_kind,
                focus,
            )
            queries = [
                str(packet.get("query") or "")
                for packet in source_packets
                if packet.get("query")
            ]
            reused = False
        retrieval_ms = _elapsed_ms(retrieval_started_at)

        synthesis_started_at = perf_counter()
        output_format = "pptx" if doc_kind == "ppt" else "docx"
        structure = self._synthesize_office_structure(topic, source_packets, output_format, focus)
        synthesis_ms = _elapsed_ms(synthesis_started_at)

        if doc_kind == "ppt":
            slides = structure.get("slides") or structure.get("sections") or []
            slides = self._normalize_ppt_sections(topic, slides, focus, source_packets)
            compose_payload = {
                "title": str(structure.get("title") or topic),
                "subtitle": str(structure.get("subtitle") or "基于公开资料整理"),
                "slides": slides,
                "filename": topic,
                "theme": self._select_ppt_theme(user_input, focus),
            }
            plan_display = "PPT 大纲：\n" + "\n".join(
                f"  {index + 1}. {slide.get('title') or '未命名'}"
                for index, slide in enumerate(slides)
            )
        else:
            # 确保传递所有模板需要的字段
            compose_payload = {
                "template_id": "business_report_docx",
                "data": {
                    "title": structure.get("title") or topic,
                    "subtitle": structure.get("subtitle") or "基于公开资料整理",
                    "summary": structure.get("summary") or "",
                    "key_findings": structure.get("key_findings") or "",
                    "next_steps": structure.get("next_steps") or "",
                    "date": structure.get("date") or "",
                    "prepared_for": structure.get("prepared_for") or "内部参考",
                    "sections": structure.get("sections") or [],
                },
                "filename": topic,
            }
            plan_display = f"Word 报告计划：{topic}"

        return {
            "topic": topic,
            "focus": focus,
            "user_input": user_input,
            "plan_display": plan_display,
            "compose_payload": compose_payload,
            "stage_timings_ms": {
                "retrieval": retrieval_ms,
                "synthesis": synthesis_ms,
            },
            "research_summary": {
                "query_count": len(queries),
                "source_count": sum(len(packet.get("results") or []) for packet in source_packets),
                "queries": queries,
                "reused": reused,
            },
        }

    def _apply_direct_document_payload(
        self,
        session: Session,
        *,
        doc_kind: str,
        payload: dict,
        user_input: str,
        response_started_at: float,
    ) -> str:
        topic = str(payload.get("topic") or "当前主题")
        focus = str(payload.get("focus") or "overview")
        clarification_message = str(payload.get("clarification_message") or "").strip()
        if clarification_message:
            if payload.get("clarification_mode") == "chat":
                message = Message(
                    role="assistant",
                    content=clarification_message,
                    metadata={
                        "response_ms": _elapsed_ms(response_started_at),
                        "office_intent_clarification_payload": {
                            "doc_kind": doc_kind,
                            "focus": focus,
                            "original_user_input": user_input,
                        },
                    },
                )
                session.messages.append(message)
                session.status = SessionStatus.IDLE
                session.touch()
                return clarification_message
            message = self._create_office_clarification_message(
                doc_kind=doc_kind,
                topic=topic,
                focus=focus,
                clarification_message=clarification_message,
                original_user_input=user_input,
                response_started_at=response_started_at,
            )
        else:
            message = self._create_office_pending_message(
                doc_kind=doc_kind,
                topic=topic,
                focus=focus,
                user_input=str(payload.get("user_input") or user_input),
                plan_display=str(payload.get("plan_display") or ""),
                compose_payload=dict(payload.get("compose_payload") or {}),
                stage_timings_ms=dict(payload.get("stage_timings_ms") or {}),
                research_summary=dict(payload.get("research_summary") or {}),
                response_started_at=response_started_at,
            )
        session.messages.append(message)
        session.status = SessionStatus.AWAITING_CONFIRMATION
        session.touch()
        return message.content

    def _create_office_pending_message(self, **kwargs) -> Message:
        return self._office_task_runner().create_office_pending_message(**kwargs)

    def _create_office_clarification_message(
        self,
        *,
        doc_kind: str,
        topic: str,
        focus: str,
        clarification_message: str,
        original_user_input: str,
        response_started_at: float,
    ) -> Message:
        noun = "PPT" if doc_kind == "ppt" else "Word 报告"
        task_event = {
            "task_id": f"office_{doc_kind}_{topic}_clarify",
            "status": "awaiting_confirm",
            "task_type": f"资料增强型{noun}需求确认",
            "runtime_mode": "document",
            "execution_path": "research_then_document",
            "message": "需要先补充具体修改方向。",
            "steps": [{"label": "确认主题与范围", "status": "active"}],
            "confirmation_request": {
                "kind": "ambiguity_resolution",
                "stage": "clarifying",
                "message": clarification_message,
                "blocking": True,
                "options": ["approve", "reject"],
            },
            **self._build_office_task_context(
                user_input=original_user_input,
                doc_kind=doc_kind,
                topic=topic,
            ),
        }
        return Message(
            role="assistant",
            content=clarification_message,
            metadata={
                "response_ms": _elapsed_ms(response_started_at),
                "processing_mode": f"evidence_{doc_kind}",
                "content_focus": focus,
                "task_event": task_event,
                "office_clarification_payload": {
                    "doc_kind": doc_kind,
                    "topic": topic,
                    "focus": focus,
                    "original_user_input": original_user_input,
                },
            },
        )

    def complete_pending_office_task(
        self,
        session: Session,
        pending_message: Message,
        response_started_at: float,
    ) -> Message:
        return self._office_task_runner().complete_pending_office_task(
            session,
            pending_message,
            response_started_at,
        )

    def reject_pending_office_task(
        self,
        pending_message: Message,
        response_started_at: float,
    ) -> Message:
        return self._office_task_runner().reject_pending_office_task(
            pending_message,
            response_started_at,
        )

    def resume_pending_office_clarification(
        self,
        session: Session,
        pending_message: Message,
        user_input: str,
        response_started_at: float,
    ) -> Message:
        return self._office_task_runner().resume_pending_office_clarification(
            session,
            pending_message,
            user_input,
            response_started_at,
        )

    def stream_resume_pending_office_clarification(self, *args, **kwargs):
        yield from self._office_task_runner().stream_resume_pending_office_clarification(
            *args,
            **kwargs,
        )

    def stream_complete_pending_office_task(self, *args, **kwargs):
        yield from self._office_task_runner().stream_complete_pending_office_task(*args, **kwargs)

    # ──────────────────────────────────────────────────────────────
    # 五阶段文档处理流程
    # ──────────────────────────────────────────────────────────────

    def _process_document_request(
        self,
        session: Session,
        user_input: str,
        doc_kind: str,
    ) -> dict:
        """五阶段文档处理流程：意图识别 → 研究证据包 → 内容规划 → 执行 → 审查"""

        # 阶段 1: 意图识别
        intent = self._classify_intent(user_input, doc_kind)
        if not intent["topic"]:
            return {"error": "无法识别文档主题", "clarification_needed": True}

        # 阶段 2: 研究证据包
        evidence = self._collect_evidence(intent)

        # 阶段 3: 内容规划
        content_plan = self._plan_content(intent, evidence)

        # 阶段 4: 执行
        result = self._execute_document_creation(intent, content_plan)

        # 阶段 5: 审查
        if result.get("file_path"):
            verification = self._verify_document(result["file_path"], doc_kind, content_plan)
            result["verification"] = verification

        return result

    def _classify_intent(self, user_input: str, doc_kind: str) -> dict:
        """阶段 1: 意图识别"""
        resolver = self._office_request_resolver()
        intent_info = resolver.classify_office_intent(user_input)

        return {
            "topic": intent_info.get("topic"),
            "doc_kind": doc_kind,
            "needs_search": intent_info.get("needs_search", False),
            "user_input": user_input,
        }

    def _collect_evidence(self, intent: dict) -> dict:
        """阶段 2: 研究证据包"""
        topic = intent["topic"]
        source_packets = self._search_office_sources(
            session=None,
            topic=topic,
            user_input=intent["user_input"],
            doc_kind=intent["doc_kind"],
            focus="research" if intent["needs_search"] else "overview",
        )

        return {
            "source_packets": source_packets,
            "queries": [p.get("query") for p in source_packets],
        }

    def _plan_content(self, intent: dict, evidence: dict) -> dict:
        """阶段 3: 内容规划"""
        topic = intent["topic"]
        source_packets = evidence["source_packets"]
        doc_kind = intent["doc_kind"]

        if doc_kind == "ppt":
            return self._structure_for_pptx(topic, self._collect_evidence_points(source_packets))
        else:
            return self._structure_for_docx(topic, self._collect_evidence_points(source_packets))

    def _execute_document_creation(self, intent: dict, content_plan: dict) -> dict:
        """阶段 4: 执行"""
        from packages.agent_core.tools.builtin import create_presentation_from_outline, render_document_template

        doc_kind = intent["doc_kind"]

        if doc_kind == "ppt":
            return create_presentation_from_outline(
                title=content_plan.get("title"),
                subtitle=content_plan.get("subtitle"),
                slides=content_plan.get("slides"),
                filename=intent["topic"],
            )
        else:
            return render_document_template(
                template_id="business_report_docx",
                data=content_plan,
                filename=intent["topic"],
            )

    def _verify_document(self, file_path: str, doc_kind: str, content_plan: dict) -> dict:
        """阶段 5: 审查"""
        from packages.agent_core.verifier import verify_document_quality

        expected_pages = len(content_plan.get("slides", [])) + 1 if doc_kind == "ppt" else None

        return verify_document_quality(
            file_path=file_path,
            output_format="pptx" if doc_kind == "ppt" else "docx",
            expected_pages=expected_pages,
        )

    def _build_office_task_context(
        self,
        *,
        user_input: str,
        doc_kind: str,
        topic: str,
        file_path: str = "",
        compose_payload: dict | None = None,
        research_summary: dict | None = None,
    ) -> dict:
        output_format = "pptx" if doc_kind == "ppt" else "docx"
        payload_title = str(
            (compose_payload or {}).get("title")
            or (compose_payload or {}).get("topic")
            or topic
        )
        target_path = file_path or str((compose_payload or {}).get("file_path") or "")
        return {
            "runtime_mode": "document",
            "execution_path": "research_then_document",
            "artifact_kind": output_format,
            "input_sources": [
                {
                    "kind": "user_request",
                    "label": "用户需求",
                    "detail": f"{payload_title}；{user_input}",
                },
                {
                    "kind": "research",
                    "label": "公开资料",
                    "detail": f"检索 {len((research_summary or {}).get('queries') or [])} 组查询",
                },
            ],
            "output_target": {
                "title": payload_title,
                "file_path": target_path,
                "output_format": output_format,
            },
        }

    def _build_office_confirmation_request(
        self,
        doc_kind: str,
        topic: str,
        focus: str,
        compose_payload: dict,
        plan_display: str,
    ) -> dict:
        noun = "PPT" if doc_kind == "ppt" else "Word 报告"
        return {
            "kind": "plan_review",
            "stage": "planned",
            "message": f"即将生成《{topic}》{noun} 文件，确认后写入 create_files。",
            "blocking": True,
            "options": ["approve", "reject"],
        }

    def _build_office_progress_event(self, *args, **kwargs) -> dict:
        return self._office_task_runner().build_progress_event(*args, **kwargs)

    def _format_stage_duration(self, ms: int) -> str:
        if ms >= 1000:
            return f"{ms / 1000:.1f}s"
        return f"{ms}ms"

    def _elapsed_ms(self, started_at: float) -> int:
        return _elapsed_ms(started_at)

    def _execute_logged_tool_batch(
        self,
        session: Session,
        assistant_content: str,
        tool_specs: list[tuple[str, dict]],
    ) -> list[dict]:
        results = []
        tool_calls = [
            ToolCallInfo(id=f"call_{uuid4().hex[:8]}", name=name, arguments=arguments)
            for name, arguments in tool_specs
        ]
        session.messages.append(
            Message(
                role="assistant",
                content=assistant_content,
                tool_calls=tool_calls,
            )
        )
        for call in tool_calls:
            tool_func = get_tool_func(call.name)
            if tool_func is None:
                result = {"error": f"未知工具: {call.name}"}
            else:
                token = set_current_session_id(session.id)
                try:
                    result = tool_func(**call.arguments)
                except Exception as exc:
                    result = {"error": f"工具执行失败: {exc}"}
                finally:
                    reset_current_session_id(token)
            results.append(result)
            session.messages.append(
                Message(
                    role="tool",
                    content=json.dumps(result, ensure_ascii=False),
                    tool_name=call.name,
                    tool_call_id=call.id,
                )
            )
        return results

    def _yield_logged_tool_events(self, session: Session, start_index: int):
        for message in session.messages[start_index:]:
            if message.tool_calls:
                names = [call.name for call in message.tool_calls]
                yield f"\0TOOL_CALL_START:{json.dumps(names, ensure_ascii=False)}\0"
            if message.role == "tool" and message.tool_name:
                try:
                    result = json.loads(message.content)
                except Exception:
                    result = {"content": message.content}
                serialized = json.dumps(result, ensure_ascii=False)
                yield f"\0TOOL_RESULT:{message.tool_name}:{serialized}\0"

    def _search_office_sources(
        self,
        session: Session,
        topic: str,
        user_input: str,
        doc_kind: str,
        focus: str,
    ) -> list[dict]:
        queries = self._build_fallback_office_queries(topic, user_input, focus)
        packets = []
        tool_func = get_tool_func("web_search")
        for item in queries:
            result = tool_func(item["query"], max_results=5) if tool_func else {"results": []}
            packets.append(
                {
                    "angle": item["angle"],
                    "query": item["query"],
                    "results": result.get("results") or [],
                }
            )
        return packets

    def _build_fallback_office_queries(
        self,
        topic: str,
        user_input: str,
        focus: str,
    ) -> list[dict]:
        queries = [
            {"angle": "行业影响", "query": f"{topic} 行业影响 数据 趋势 2025"},
            {"angle": "应用案例", "query": f"{topic} 医疗 金融 制造 教育 零售 应用案例"},
            {"angle": "机构资料", "query": f"{topic} 官方报告 机构研究 白皮书 统计数据"},
        ]
        if focus == "research":
            queries.extend(
                [
                    {"angle": "权威资料", "query": f"{topic} 研究报告 市场规模 投资 生产力"},
                    {"angle": "趋势挑战", "query": f"{topic} 挑战 风险 治理 趋势"},
                ]
            )
        return queries

    def _synthesize_office_structure(
        self,
        topic: str,
        source_packets: list[dict],
        output_format: str,
        focus: str,
    ) -> dict:
        return self._build_fallback_office_structure(topic, source_packets, output_format, focus)

    def _build_fallback_office_structure(
        self,
        topic: str,
        source_packets: list[dict],
        output_format: str,
        focus: str,
    ) -> dict:
        evidence = self._collect_evidence_points(source_packets)
        if output_format == "pptx":
            return self._structure_for_pptx(topic, evidence)
        return self._structure_for_docx(topic, evidence)

    def _structure_for_pptx(self, topic: str, evidence: list[str]) -> dict:
        """为 PPT 结构化内容"""
        slides = []

        # 分类证据
        data_evidence = [e for e in evidence if any(kw in e for kw in ["%", "万", "亿", "增长", "下降", "提升"])]
        case_evidence = [e for e in evidence if any(kw in e for kw in ["案例", "例如", "比如", "具体"])]
        mechanism_evidence = [e for e in evidence if any(kw in e for kw in ["机制", "原理", "流程", "方法", "策略", "步骤"])]

        # 第1页：概述
        overview_body = (
            evidence[0]
            if evidence
            else "资料不足：未检索到可用于支撑该主题概述的公开证据。"
        )
        slides.append({
            "title": f"{topic}概述",
            "body": overview_body,
            "layout": "statement",
            "key_message": f"{topic}正在从概念走向落地应用。",
        })

        # 第2页：关键数据（如果有数据证据）
        if data_evidence:
            slides.append({
                "title": f"{topic}关键数据",
                "body": data_evidence[0],
                "layout": "kpi",
                "metrics": self._extract_metrics_from_evidence(data_evidence[0]),
            })
        else:
            # Do not manufacture KPI values when retrieval produced no data.
            slides.append({
                "title": f"{topic}数据缺口",
                "body": (
                    "资料不足：未检索到可复核的量化指标，"
                    "需补充权威统计或用户提供的数据后再形成数据页。"
                ),
                "layout": "kpi",
                "metrics": [],
            })

        # 第3页：应用案例（如果有案例证据）
        if case_evidence:
            slides.append({
                "title": f"{topic}应用案例",
                "body": case_evidence[0],
                "layout": "section",
            })
        else:
            slides.append({
                "title": f"{topic}应用场景",
                "body": "资料不足：未检索到可核验的行业案例，暂不对具体应用场景作事实性判断。",
                "layout": "section",
            })

        # 第4页：实施机制（如果有机制证据）
        if mechanism_evidence:
            slides.append({
                "title": f"{topic}实施机制",
                "body": mechanism_evidence[0],
                "layout": "system",
            })
        else:
            slides.append({
                "title": f"{topic}落地路径",
                "body": "资料不足：未检索到可复核的实施方法或案例，需补充一手资料后形成落地路径。",
                "layout": "system",
            })

        # 第5页：挑战与机遇
        challenge_body = (
            evidence[-2]
            if len(evidence) > 1
            else "资料不足：当前证据不足以比较机会与风险，建议补充业务、合规和成本数据。"
        )
        slides.append({
            "title": f"{topic}的挑战与机遇",
            "body": challenge_body,
            "layout": "comparison",
            "comparison": {
                "left_label": "机遇",
                "right_label": "挑战",
                "left": ["效率提升", "成本降低", "体验改善"],
                "right": ["数据质量", "隐私合规", "人才短缺"],
            },
        })

        # 第6页：结论
        conclusion_body = (
            evidence[-1]
            if evidence
            else "结论待补充：请先提供或检索足够的可核验证据，再形成行动建议。"
        )
        slides.append({
            "title": "总结与展望",
            "body": conclusion_body,
            "layout": "closing",
            "key_message": f"{topic}是未来发展的重要方向，值得持续关注和投入。",
        })

        return {"title": topic, "subtitle": "基于公开资料整理", "slides": slides}

    def _structure_for_docx(self, topic: str, evidence: list[str]) -> dict:
        """为 Word 结构化内容，返回符合模板字段要求的数据"""
        from datetime import date

        sections = []

        # 分类证据
        data_evidence = [e for e in evidence if any(kw in e for kw in ["%", "万", "亿", "增长", "下降", "提升"])]
        case_evidence = [e for e in evidence if any(kw in e for kw in ["案例", "例如", "比如", "具体"])]
        mechanism_evidence = [e for e in evidence if any(kw in e for kw in ["机制", "原理", "流程", "方法", "策略", "步骤"])]

        # 概述
        overview_body = (
            evidence[0]
            if evidence
            else "资料不足：未检索到可用于支撑该主题概述的公开证据。"
        )
        sections.append({
            "title": "概述",
            "body": overview_body,
        })

        # 关键数据
        if data_evidence:
            sections.append({
                "title": "关键数据",
                "body": "\n\n".join(data_evidence[:3]),
            })

        # 应用案例
        if case_evidence:
            sections.append({
                "title": "应用案例",
                "body": "\n\n".join(case_evidence[:3]),
            })

        # 实施机制
        if mechanism_evidence:
            sections.append({
                "title": "实施机制",
                "body": "\n\n".join(mechanism_evidence[:2]),
            })

        # 总结
        conclusion_body = (
            evidence[-1]
            if evidence
            else "结论待补充：请先提供或检索足够的可核验证据，再形成行动建议。"
        )
        sections.append({
            "title": "总结",
            "body": conclusion_body,
        })

        # 生成关键发现（从证据中提取要点）
        key_findings = []
        for i, e in enumerate(evidence[:5]):
            # 提取每段证据的核心要点
            if len(e) > 20:
                key_findings.append(f"{i+1}. {e[:100]}...")
        if not key_findings:
            key_findings = ["资料不足：尚无可复核证据，暂不输出关键发现。"]

        # 生成建议行动
        next_steps = [
            "补充权威统计、原始研究或用户提供的业务数据",
            "核验关键事实、口径和适用范围后再输出行动建议",
        ]

        return {
            "title": topic,
            "subtitle": "基于公开资料整理",
            "summary": overview_body,
            "key_findings": "\n".join(key_findings),
            "next_steps": "\n".join(next_steps),
            "date": date.today().isoformat(),
            "prepared_for": "内部参考",
            "sections": sections,
        }

    def _extract_metrics_from_evidence(self, evidence: str) -> list[dict]:
        """从证据中提取指标"""
        metrics = []
        # 提取百分比
        import re
        percent_matches = re.findall(r'(\d+(?:\.\d+)?)\s*%', evidence)
        for match in percent_matches[:3]:
            metrics.append({
                "value": f"{match}%",
                "label": "增长率",
                "detail": "根据公开资料",
            })

        # 提取大数字
        large_matches = re.findall(r'(\d+(?:\.\d+)?)\s*(万|亿)', evidence)
        for match in large_matches[:2]:
            metrics.append({
                "value": f"{match[0]}{match[1]}",
                "label": "规模",
                "detail": "根据公开资料",
            })

        return metrics

    def _collect_evidence_points(self, source_packets: list[dict]) -> list[str]:
        points = []
        for packet in source_packets:
            for result in packet.get("results") or []:
                snippet = self._sanitize_source_snippet(
                    " ".join(
                        str(result.get(key) or "")
                        for key in ("title", "snippet", "raw_content")
                    )
                )
                if snippet and not self._is_low_signal_source_sentence(snippet):
                    points.append(snippet[:180])
        return points[:12]

    def _normalize_ppt_sections(
        self,
        topic: str,
        sections: list[dict],
        focus: str,
        source_packets: list[dict] | None = None,
        deck_mode: str = "",
    ) -> list[dict]:
        normalized = []
        for index, section in enumerate(sections):
            if not isinstance(section, dict):
                continue
            body = str(section.get("body") or section.get("summary") or "")
            if not body:
                body = f"{topic}在该部分体现为业务流程、组织能力和数据基础的综合变化。"
            normalized.append(
                {
                    **section,
                    "title": str(
                        section.get("title")
                        or section.get("heading")
                        or f"第 {index + 1} 页"
                    ),
                    "body": body,
                }
            )
        return normalized

    def _select_ppt_theme(self, user_input: str, focus: str) -> str:
        text = user_input or ""
        if re.search(r"(科技|AI|人工智能|智能体|算法|软件)", text, re.IGNORECASE):
            return "technology"
        if focus == "research":
            return "academic"
        if re.search(r"(创意|营销|品牌|发布会)", text):
            return "creative"
        if re.search(r"(极简|简洁)", text):
            return "minimal"
        return "corporate"

    def _sanitize_source_snippet(self, text: str) -> str:
        cleaned = self._sanitize_assistant_text(text)
        cleaned = re.sub(r"https?://\S+", "", cleaned)
        cleaned = re.sub(
            r"\b(skip to content|skip navigation|cookie settings?|sign in|subscribe)\b",
            "",
            cleaned,
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(r"(?:登录|注册|版权声明|扫一扫|阅读全文|展开全文)", "", cleaned)
        cleaned = re.sub(r"\b\w+_\d+\s+\d+人浏览\b", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s+", " ", cleaned)
        return cleaned.strip(" ，。,:：")

    def _is_low_signal_source_sentence(self, text: str) -> bool:
        lowered = (text or "").lower()
        return any(
            marker in lowered
            for marker in (
                "skip to content",
                "登录",
                "版权",
                "安装chrome",
                "人浏览",
                "目前我已经",
                "扫一扫",
                "如果",
                "最希望",
                "整合哪些工具",
            )
        )

    def _is_low_signal_source_url(self, url: str) -> bool:
        return any(
            domain in (url or "").lower()
            for domain in ("facebook.com", "twitter.com", "x.com", "csdn.net")
        )

    @staticmethod
    def _sanitize_assistant_text(content: str) -> str:
        """Remove presentation-only Markdown from user-facing chat replies."""
        cleaned_lines: list[str] = []
        for raw_line in str(content or "").splitlines():
            line = raw_line.strip()
            if not line or re.fullmatch(r"[-*_]{3,}", line):
                continue
            if "<|DSML|>" in line or "<|tool_calls|>" in line:
                continue
            if line.startswith("|") and line.endswith("|"):
                cells = [cell.strip() for cell in line.strip("|").split("|")]
                if all(re.fullmatch(r":?-{3,}:?", cell.replace(" ", "")) for cell in cells):
                    continue
                line = "；".join(cells)
            line = re.sub(r"^#{1,6}\s+", "", line)
            line = re.sub(r"^>\s?", "", line)
            line = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", r"\1（\2）", line)
            line = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1（\2）", line)
            line = re.sub(r"(\*\*|__)(.+?)\1", r"\2", line)
            line = re.sub(r"~~(.+?)~~", r"\1", line)
            line = re.sub(r"(?<!\*)\*([^*]+)\*", r"\1", line)
            line = re.sub(r"(?<!_)_([^_]+)_", r"\1", line)
            line = line.replace("`", "")
            line = re.sub(r"([：:])\s+", r"\1", line)
            if line.startswith(("- ", "* ")):
                line = f"• {line[2:].strip()}"
            cleaned_lines.append(line)
        return "\n".join(cleaned_lines).strip()


def _json_dumps(obj) -> str:
    import json

    return json.dumps(obj, ensure_ascii=False)


def _elapsed_ms(started_at: float) -> int:
    return max(1, round((perf_counter() - started_at) * 1000))


def _parse_confirmation_intent(text: str) -> bool | None:
    normalized = str(text or "").strip().lower().strip("。！!，,？?")
    if normalized in APPROVE_WORDS:
        return True
    if normalized in REJECT_WORDS:
        return False
    return None


def _describe_file_write(tool_calls: list[ToolCallInfo]) -> str:
    formats: list[str] = []
    for call in tool_calls:
        arguments = call.arguments or {}
        if call.name == "save_content":
            formats.append(str(arguments.get("format") or "文件").upper())
        elif call.name == "render_document_template":
            template_id = str(arguments.get("template_id") or "")
            formats.append("PPTX" if template_id.endswith("pptx") else "DOCX")
        elif call.name == "create_presentation_from_outline":
            formats.append("PPTX")
        elif call.name.startswith("create_"):
            formats.append(call.name.removeprefix("create_").upper())
        else:
            formats.append("文件")
    label = "、".join(dict.fromkeys(formats)) or "文件"
    return f"准备生成并保存 {label}"


def _build_content_preview(tool_calls: list[ToolCallInfo]) -> str:
    """从 pending tool_calls 中提取内容预览，用于确认前展示给用户。"""
    parts: list[str] = []
    for call in tool_calls:
        args = call.arguments or {}
        if call.name in ("write_content", "edit_content"):
            title = args.get("title", "")
            content = args.get("content", "")
            if title:
                parts.append(f"标题：{title}")
            if content:
                if len(content) > 500:
                    parts.append(f"{content[:500]}……（共 {len(content)} 字）")
                else:
                    parts.append(content)
        elif call.name == "save_content":
            fmt = str(args.get("format") or "文件").upper()
            parts.append(f"将草稿保存为 {fmt} 格式")
        elif call.name == "create_presentation_from_outline":
            slides = args.get("slides", [])
            if slides:
                lines = [f"  {i + 1}. {s.get('title', '未命名')}" for i, s in enumerate(slides)]
                parts.append("PPT 大纲：\n" + "\n".join(lines))
        elif call.name == "render_document_template":
            template_id = args.get("template_id", "")
            parts.append(f"使用模板 {template_id} 生成文档")
        elif call.name.startswith("create_"):
            fmt = call.name.removeprefix("create_").upper()
            path = args.get("path", "")
            parts.append(f"创建 {fmt} 文件：{path}" if path else f"创建 {fmt} 文件")
        else:
            parts.append(f"{call.name}: {json.dumps(args, ensure_ascii=False)[:200]}")
    return "\n\n".join(parts) if parts else ""
