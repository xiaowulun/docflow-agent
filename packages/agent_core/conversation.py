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
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from datetime import date
from pathlib import Path
from time import perf_counter
from urllib.parse import urlparse, urlunparse
from uuid import uuid4

from openai import OpenAI

from apps.api.app.services.document_store import get_document_store
from apps.api.app.services.task_quality_store import get_task_quality_store
from config import llm_completion_options, settings
from packages.agent_core.content_context_resolver import ContentContextResolver
from packages.agent_core.office_request_resolver import OfficeRequestResolver
from packages.agent_core.office_task_runner import OfficeTaskRunner
from packages.agent_core.orchestrator import Orchestrator
from packages.agent_core.task_runtime import get_task_runtime_registry
from packages.agent_core.tools import BUILTIN_TOOLS, get_tool_func
from packages.agent_core.tools.builtin import (
    reset_current_session_id,
    set_current_session_id,
)
from packages.agent_core.verifier import validate_slide_content
from packages.schemas.conversation import (
    Message,
    Session,
    SessionStatus,
    ToolCallInfo,
    ToolInfo,
)
from packages.schemas.plan import Action, ActionType

FILE_WRITE_TOOLS = {
    "export_revised_content_as_docx",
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
_TUTORIAL_REQUEST_MARKERS = ("快速入门", "入门", "教程", "教学", "学习", "实操", "基础")
_SCRAPED_NOISE_PATTERN = re.compile(
    r"(?:\bimage\s*\d+\b|展开全部|收起(?:全文|图片)?|免费复制|"
    r"%\d{3,}%|登录(?:社区)?|后您可以享受以下权益)",
    flags=re.IGNORECASE,
)
MODEL_STREAM_FIRST_CHUNK_TIMEOUT_S = 12
MODEL_STREAM_IDLE_TIMEOUT_S = 20
MODEL_STREAM_OPEN_TIMEOUT_S = 12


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
        self._task_runtime = get_task_runtime_registry()
        self._document_orchestrators = self._task_runtime._orchestrators

    def _get_task_runtime(self):
        runtime = getattr(self, "_task_runtime", None)
        if runtime is None:
            runtime = get_task_runtime_registry()
            setattr(self, "_task_runtime", runtime)
        local = getattr(self, "_document_orchestrators", None)
        if isinstance(local, dict) and local is not runtime._orchestrators:
            runtime._orchestrators.update(local)
        self._document_orchestrators = runtime._orchestrators
        return runtime

    def _register_document_orchestrator(
        self,
        task_id: str,
        orchestrator: Orchestrator,
    ) -> Orchestrator:
        runtime = self._get_task_runtime()
        return runtime.register(task_id, orchestrator)

    def _resolve_document_orchestrator(
        self,
        task_id: str,
        snapshot: dict | None = None,
    ) -> Orchestrator | None:
        runtime = self._get_task_runtime()
        if snapshot is None:
            snapshot = get_task_quality_store().get_task_snapshot(task_id)
        return runtime.resolve(task_id, snapshot)

    def get_available_tools(self) -> list[ToolInfo]:
        """返回可用工具的展示信息"""
        return [
            ToolInfo(
                name=t["function"]["name"],
                description=t["function"]["description"],
            )
            for t in BUILTIN_TOOLS
        ]

    def _completion_options(self, *, temperature: float = 0.3) -> dict:
        options = llm_completion_options()
        if settings.llm_thinking_mode.strip().lower() == "disabled":
            options["temperature"] = temperature
        return options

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
        pending_reply = self._complete_document_task(session, user_input, response_started_at)
        if pending_reply is not None:
            return pending_reply[0]
        if not (
            session.messages
            and session.messages[-1].role == "user"
            and session.messages[-1].content == user_input
        ):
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

            request_client = (
                self.client.with_options(timeout=30, max_retries=0)
                if hasattr(self.client, "with_options")
                else self.client
            )
            response = request_client.chat.completions.create(
                model=self.model,
                messages=api_messages,
                tools=BUILTIN_TOOLS,
                **self._completion_options(),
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
                        reasoning_content=getattr(assistant_msg, "reasoning_content", None),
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
                        if tool_name == "render_document_template" and not arguments.get(
                            "template_id"
                        ):
                            tool_result = {
                                "error": (
                                    "render_document_template 缺少必需参数 template_id，"
                                    "请提供正确的参数"
                                )
                            }
                        elif tool_name == "render_document_template" and not arguments.get("data"):
                            tool_result = {
                                "error": (
                                    "render_document_template 缺少必需参数 data，请提供正确的参数"
                                )
                            }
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
                    reasoning_content=getattr(assistant_msg, "reasoning_content", None),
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
        pending_reply = self._complete_document_task(session, user_input, response_started_at)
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

            request_client = (
                self.client.with_options(timeout=30, max_retries=0)
                if hasattr(self.client, "with_options")
                else self.client
            )
            open_executor = ThreadPoolExecutor(max_workers=1)
            try:
                open_response = open_executor.submit(
                    request_client.chat.completions.create,
                    model=self.model,
                    messages=api_messages,
                    tools=BUILTIN_TOOLS,
                    stream=True,
                    **self._completion_options(),
                )
                response = open_response.result(timeout=MODEL_STREAM_OPEN_TIMEOUT_S)
            except FuturesTimeoutError:
                final_content = (
                    f"模型流连接超时：{MODEL_STREAM_OPEN_TIMEOUT_S} 秒内未建立响应。请重试。"
                )
                session.messages.append(
                    Message(
                        role="assistant",
                        content=final_content,
                        metadata={"response_ms": _elapsed_ms(response_started_at)},
                    )
                )
                session.status = SessionStatus.ERROR
                session.touch()
                yield final_content
                yield "\0DONE\0"
                return
            except Exception as exc:
                final_content = f"模型调用失败：{exc}"
                session.messages.append(
                    Message(
                        role="assistant",
                        content=final_content,
                        metadata={"response_ms": _elapsed_ms(response_started_at)},
                    )
                )
                session.status = SessionStatus.ERROR
                session.touch()
                yield final_content
                yield "\0DONE\0"
                return
            finally:
                open_executor.shutdown(wait=False, cancel_futures=True)

            # Collect the stream behind explicit first-chunk and idle deadlines.
            # The SDK timeout only covers request creation; an upstream stream
            # can otherwise block forever on its next chunk and leave the
            # persisted session in ``thinking``.
            content_chunks = []
            reasoning_chunks = []
            tool_calls_data = {}  # id -> {name, arguments}
            stream_executor = ThreadPoolExecutor(max_workers=1)
            stream_iterator = iter(response)
            received_chunk = False
            try:
                while True:
                    next_chunk = stream_executor.submit(next, stream_iterator)
                    timeout_s = (
                        MODEL_STREAM_IDLE_TIMEOUT_S
                        if received_chunk
                        else MODEL_STREAM_FIRST_CHUNK_TIMEOUT_S
                    )
                    try:
                        chunk = next_chunk.result(timeout=timeout_s)
                    except StopIteration:
                        break
                    except FuturesTimeoutError:
                        close = getattr(response, "close", None)
                        if callable(close):
                            close()
                        phase = "首个响应分片" if not received_chunk else "后续响应分片"
                        final_content = (
                            f"模型流响应超时：{phase}在 {timeout_s} 秒内未返回。请重试。"
                        )
                        session.messages.append(
                            Message(
                                role="assistant",
                                content=final_content,
                                metadata={"response_ms": _elapsed_ms(response_started_at)},
                            )
                        )
                        session.status = SessionStatus.ERROR
                        session.touch()
                        yield final_content
                        yield "\0DONE\0"
                        return
                    received_chunk = True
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
                    if getattr(delta, "reasoning_content", None):
                        reasoning_chunks.append(delta.reasoning_content)
            finally:
                stream_executor.shutdown(wait=False, cancel_futures=True)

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
                        reasoning_content="".join(reasoning_chunks) or None,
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
                        if tc_info.name == "render_document_template" and not tc_info.arguments.get(
                            "template_id"
                        ):
                            tool_result = {
                                "error": (
                                    "render_document_template 缺少必需参数 template_id，"
                                    "请提供正确的参数"
                                )
                            }
                        elif (
                            tc_info.name == "render_document_template"
                            and not tc_info.arguments.get("data")
                        ):
                            tool_result = {
                                "error": (
                                    "render_document_template 缺少必需参数 data，请提供正确的参数"
                                )
                            }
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
                    reasoning_content="".join(reasoning_chunks) or None,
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
        description = _describe_file_write(tool_calls)
        preview = _build_content_preview(tool_calls)
        actions = [
            Action(
                tool_name=call.name,
                action_type=ActionType.EXPORT if call.name == "save_content" else ActionType.WRITE,
                description=f"{description}（{call.name}）",
                params=call.arguments,
            )
            for call in tool_calls
        ]
        orchestrator = Orchestrator()
        task = orchestrator.start_planned_document(
            user_input=session.messages[-1].content if session.messages else description,
            action=actions,
            plan_display=preview,
            expected_output=description,
        )
        self._register_document_orchestrator(task.task_id, orchestrator)
        pending["orchestrator_task_id"] = task.task_id
        pending["orchestrator_snapshot"] = orchestrator.snapshot_task(task.task_id)
        reply = f"内容已准备好，{description}。请回复“确认”后写入文件。"
        session.messages.append(
            Message(
                role="assistant",
                content=reply,
                metadata={
                    "document_task": pending,
                    "response_ms": _elapsed_ms(response_started_at),
                    "task_event": {
                        "task_id": task.task_id,
                        "status": "awaiting_confirm",
                        "task_type": "文件写入",
                        "runtime_mode": "document",
                        "execution_path": "direct_chat_tool",
                        "artifact_kind": "file",
                        "plan_display": preview,
                        "confirmation_request": task.confirmation_request.model_dump(mode="json"),
                        "message": None,
                        "error": None,
                        "result": None,
                        "task_snapshot": pending["orchestrator_snapshot"],
                    },
                },
            )
        )
        session.status = SessionStatus.AWAITING_CONFIRMATION
        session.touch()
        return reply

    def _complete_document_task(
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
                if (message.metadata or {}).get("document_task", {}).get("tool_calls")
            ),
            None,
        )
        if pending_message is None:
            return None

        pending = (pending_message.metadata or {}).get("document_task") or {}
        task_id = str(pending.get("orchestrator_task_id") or "")
        orchestrator = self._resolve_document_orchestrator(
            task_id,
            pending.get("orchestrator_snapshot"),
        )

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
        if orchestrator is None or not task_id:
            reply = "无法恢复待确认的文件写入任务；为避免未确认写入，本次不会执行。请重新发起请求。"
            pending_message.metadata["document_task"] = {}
            session.messages.append(
                Message(
                    role="assistant",
                    content=reply,
                    metadata={
                        "response_ms": _elapsed_ms(response_started_at),
                        "task_event": {
                            "task_id": task_id or None,
                            "status": "failed",
                            "task_type": "文件写入",
                            "message": reply,
                            "error": "orchestrator runtime unavailable",
                        },
                    },
                )
            )
            session.status = SessionStatus.ERROR
            session.touch()
            return reply, []
        if intent is False:
            reply = "已取消，本次没有写入任何文件。"
            pending_message.metadata["document_task"] = {}
            orchestrator.reject_confirmation(task_id)
            session.messages.append(
                Message(
                    role="assistant",
                    content=reply,
                    metadata={
                        "response_ms": _elapsed_ms(response_started_at),
                        "task_event": {
                            "task_id": task_id,
                            "status": "rejected",
                            "task_type": "文件写入",
                            "message": "已取消文件写入。",
                        },
                    },
                )
            )
            session.status = SessionStatus.IDLE
            session.touch()
            return reply, []

        raw_calls = list(pending.get("tool_calls") or [])
        pending_message.metadata["document_task"] = {}
        results: list[tuple[str, dict]] = []
        raw_call_ids = [str(raw_call.get("id") or "") for raw_call in raw_calls]
        raw_call_index = 0

        def execute_action(action: Action) -> dict:
            nonlocal raw_call_index
            call_id = raw_call_ids[raw_call_index] if raw_call_index < len(raw_call_ids) else ""
            raw_call_index += 1
            name = action.tool_name
            tool_func = get_tool_func(name)
            if tool_func is None:
                result = {"error": f"未知工具: {name}"}
            else:
                token = set_current_session_id(session.id)
                try:
                    result = tool_func(**action.params)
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
                    tool_call_id=call_id,
                )
            )
            return result

        orchestrator.confirm(task_id)
        execution = orchestrator.execute_document(
            task_id,
            execute_action=execute_action,
            verify_action=self._verify_file_write_action,
        )
        if not execution["success"]:
            error = execution.get("error") or (execution.get("verification") or {}).get("error")
            reply = f"文件写入失败：{error or '校验未通过'}"
            result_task_event = {
                "task_id": task_id,
                "status": "failed",
                "task_type": "文件写入",
                "runtime_mode": "document",
                "execution_path": "direct_chat_tool",
                "message": reply,
                "error": error,
                "result": execution,
                "task_snapshot": orchestrator.snapshot_task(task_id),
            }
            session.status = SessionStatus.ERROR
        else:
            output_paths = [
                str(result.get("file_path") or result.get("output_path"))
                for _, result in results
                if result.get("file_path") or result.get("output_path")
            ]
            reply = "文件已生成并保存。"
            if output_paths:
                reply = f"文件已生成并保存：{output_paths[-1]}"
            output_files = [
                {
                    "content_id": result.get("content_id") or result.get("id"),
                    "title": str(
                        result.get("title")
                        or str(result.get("file_path") or result.get("output_path")).rsplit("/", 1)[
                            -1
                        ]
                    ),
                    "file_path": str(result.get("file_path") or result.get("output_path")),
                    "output_format": str(result.get("format") or ""),
                }
                for _name, result in results
                if result.get("file_path") or result.get("output_path")
            ]
            result_task_event = {
                "task_id": task_id,
                "status": "done",
                "task_type": "文件写入",
                "runtime_mode": "document",
                "execution_path": "direct_chat_tool",
                "message": reply,
                "result": {
                    "success": True,
                    "file_path": output_paths[-1] if output_paths else None,
                    "output_files": output_files,
                }
                if output_paths
                else {"success": True, "output_files": []},
                "task_snapshot": orchestrator.snapshot_task(task_id),
            }
            session.status = SessionStatus.IDLE
        session.messages.append(
            Message(
                role="assistant",
                content=reply,
                metadata={
                    "response_ms": _elapsed_ms(response_started_at),
                    "task_event": result_task_event,
                },
            )
        )
        session.touch()
        return reply, results

    @staticmethod
    def _verify_file_write_action(action: Action, output: dict) -> dict:
        """Re-read file-backed tool outputs before the orchestrator marks them done."""
        file_path = str(
            output.get("file_path")
            or output.get("output_path")
            or action.params.get("file_path")
            or ""
        ).strip()
        if not file_path:
            return {
                "passed": False,
                "checks": [
                    {
                        "name": f"{action.tool_name}_verification_target",
                        "passed": False,
                        "detail": (
                            "工具未返回或声明可重新读取的文件路径，拒绝将副作用标记为已校验。"
                        ),
                    }
                ],
            }
        path = Path(file_path)
        exists = path.is_file()
        non_empty = exists and path.stat().st_size > 0
        return {
            "passed": exists and non_empty,
            "checks": [
                {
                    "name": f"output_file_{path.name}_exists",
                    "passed": exists,
                    "detail": file_path,
                },
                {
                    "name": f"output_file_{path.name}_not_empty",
                    "passed": non_empty,
                    "detail": "文件为空" if exists and not non_empty else file_path,
                },
            ],
        }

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
                **self._completion_options(temperature=0.2),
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
                            **(
                                {"reasoning_content": m.reasoning_content}
                                if m.reasoning_content
                                else {}
                            ),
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

    def _content_context_resolver(self) -> ContentContextResolver:
        resolver = getattr(self, "_content_context", None)
        if resolver is None:
            resolver = ContentContextResolver(self._infer_content_binding_with_llm)
            self._content_context = resolver
        return resolver

    def _infer_content_binding_with_llm(self, prompt: str) -> str | None:
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "system", "content": prompt}],
                max_tokens=80,
                **self._completion_options(temperature=0),
            )
            return response.choices[0].message.content
        except Exception:
            return None

    def _resolve_content_binding(self, session: Session, user_input: str) -> dict:
        store = get_document_store()
        documents = store.list_by_session(session.id)
        candidates = [
            {
                "id": document.id,
                "title": document.title,
                "updated_at": document.updated_at.isoformat(),
            }
            for document in documents
        ]
        decision = self._content_context_resolver().resolve(
            user_input=user_input,
            active_content_id=session.active_content_id,
            candidates=candidates,
        )
        if decision.get("decision") == "reuse_current":
            session.active_content_id = decision["content_id"]
            session.active_content_title = decision["title"]
            session.touch()
        return decision

    def _prepare_bound_content_task_payload(
        self,
        session: Session,
        user_input: str,
        doc_kind: str,
        binding: dict,
    ) -> dict | None:
        if doc_kind != "docx":
            return {
                "topic": str(binding.get("title") or "当前内容"),
                "focus": "current_content",
                "clarification_mode": "chat",
                "clarification_message": (
                    "当前版本只能直接整理为 Word；如需基于这份内容制作 PPT，"
                    "请说明页面结构和展示重点。"
                ),
            }
        content_id = str(binding.get("content_id") or "")
        document = get_document_store().get(content_id)
        if document is None or document.session_id != session.id or not document.content.strip():
            return {
                "topic": str(binding.get("title") or "当前内容"),
                "focus": "current_content",
                "clarification_mode": "chat",
                "clarification_message": (
                    "当前内容没有可恢复的完整正文，不能安全地据此生成 Word。"
                    "请先提供正文或重新生成草稿。"
                ),
            }

        revised_content = document.content
        charts: list[dict] = []
        if self._bound_request_needs_revision(user_input):
            revision = self._revise_bound_content(
                document.title,
                document.content,
                user_input,
            )
            if revision is None:
                return {
                    "topic": document.title,
                    "focus": "current_content",
                    "clarification_mode": "chat",
                    "clarification_message": (
                        "我已绑定当前草稿，但未能可靠完成这次修改计划；"
                        "请补充希望保留或删除哪些表格、章节或数据。"
                    ),
                }
            revised_content, charts = revision

        operation = (
            "按你的要求修订当前草稿并导出 Word"
            if revised_content != document.content
            else "将当前草稿整理并导出 Word"
        )
        return {
            "topic": document.title,
            "focus": "current_content",
            "user_input": user_input,
            "plan_display": f"当前内容：{document.title}\n处理：{operation}\n产物：Word 文档",
            "compose_payload": {
                "_compose_tool": "export_revised_content_as_docx",
                "source_content_id": document.id,
                "content": revised_content,
                "title": document.title,
                "filename": document.title,
                "charts": charts,
            },
            "stage_timings_ms": {},
            "research_summary": {"reused": True, "queries": [], "source_count": 0},
            "content_binding": binding,
        }

    @staticmethod
    def _build_content_binding_clarification(doc_kind: str, binding: dict) -> dict:
        document_name = "PPT" if doc_kind == "ppt" else "Word 文档"
        title = str(binding.get("title") or "当前内容")
        return {
            "topic": title,
            "focus": "current_content",
            "clarification_mode": "chat",
            "clarification_message": (
                f"我当前绑定的是《{title}》。你是要继续处理它，还是要新建一份"
                f"{document_name}？如果新建，请直接补充新主题。"
            ),
        }

    @staticmethod
    def _bound_request_needs_revision(user_input: str) -> bool:
        pattern = r"(?:增|删|减|改|调整|精简|压缩|扩写|重写|润色|表格|图表|图形|章节|内容|要点)"
        return bool(re.search(pattern, user_input))

    def _revise_bound_content(
        self,
        title: str,
        content: str,
        user_input: str,
    ) -> tuple[str, list[dict]] | None:
        prompt = (
            "你是文档修订角色。根据用户要求修订现有 Markdown 草稿，只输出修订后的完整正文，"
            "不解释、不加代码围栏。必须保留原主题、主要结构、已有事实和数据；不能编造。"
            "若用户要求减少表格，保留最有价值的表格，其余改成简洁段落或列表。"
            "如果用户要求要点、概括或图表：每个要点至少写出结论、数据证据和影响/策略，"
            "不得只写一句数据罗列。可将 2 到 4 组有明确数值来源的数据写成图表规格，"
            "每行一个，格式严格为：<!--DOCFLOW_CHART {JSON}-->。JSON 必须包含 title、"
            "after_heading、categories（字符串数组）、series_name、values（数字数组），"
            "categories 和 values 长度相同；只能使用原稿已有数值。\n"
            f"标题：{title}\n用户要求：{user_input}\n现有草稿：\n{content}"
        )
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "system", "content": prompt}],
                max_tokens=min(12000, max(2000, int(len(content) / 1.2))),
                **self._completion_options(temperature=0.2),
            )
            revised = str(response.choices[0].message.content or "").strip()
        except Exception:
            return None
        revised, charts = self._extract_docflow_chart_specs(revised)
        minimum_length = max(400, int(len(content) * 0.5))
        if content.count("#") >= 10 and re.search(r"(?:要点|摘要|简报)", title + user_input):
            minimum_length = max(minimum_length, 2800)
        if len(revised) < minimum_length:
            return None
        return revised, charts

    @staticmethod
    def _extract_docflow_chart_specs(content: str) -> tuple[str, list[dict]]:
        pattern = re.compile(r"<!--DOCFLOW_CHART\s+(\{.*?\})\s*-->")
        charts: list[dict] = []
        for raw_spec in pattern.findall(content):
            try:
                spec = json.loads(raw_spec)
            except (TypeError, ValueError):
                continue
            categories = spec.get("categories")
            values = spec.get("values")
            if (
                not isinstance(categories, list)
                or not isinstance(values, list)
                or not 2 <= len(categories) <= 8
                or len(categories) != len(values)
                or not all(isinstance(item, str) and item.strip() for item in categories)
                or not all(isinstance(item, (int, float)) for item in values)
            ):
                continue
            title = str(spec.get("title") or "").strip()
            after_heading = str(spec.get("after_heading") or "").strip()
            series_name = str(spec.get("series_name") or "数值").strip()
            if title and after_heading:
                charts.append(
                    {
                        "title": title,
                        "after_heading": after_heading,
                        "categories": categories,
                        "series_name": series_name,
                        "values": values,
                    }
                )
        return pattern.sub("", content).strip(), charts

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
        *,
        topic_override: str | None = None,
    ) -> dict | None:
        resolver = self._office_request_resolver()
        context = resolver.resolve_office_request_context(
            session,
            user_input,
            doc_kind,
        )
        if context is None:
            return None
        topic = str(topic_override or context.get("topic") or "").strip()
        focus = str(context.get("focus") or "overview")
        document_intent = dict(context.get("document_intent") or {})
        if topic_override:
            classify_intent = getattr(resolver, "classify_document_intent", None)
            if callable(classify_intent):
                document_intent = classify_intent(
                    user_input=user_input,
                    doc_kind=doc_kind,
                    topic=topic,
                    focus=focus,
                )
        clarification_message = str(context.get("clarification_message") or "").strip()
        if clarification_message:
            return {
                "topic": topic,
                "focus": focus,
                "clarification_message": clarification_message,
            }
        annual_scope_clarification = self._build_incomplete_annual_scope_clarification(
            user_input,
            topic,
            doc_kind,
        )
        if annual_scope_clarification:
            return {
                "topic": topic,
                "focus": focus,
                "clarification_mode": "task",
                "clarification_message": annual_scope_clarification,
            }
        planner = getattr(resolver, "plan_document_semantics", None)
        semantic_plan = (
            planner(
                topic=topic,
                doc_kind=doc_kind,
                document_intent=document_intent,
            )
            if callable(planner)
            else {}
        )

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
                document_intent,
                semantic_plan,
            )
            queries = [
                str(packet.get("query") or "") for packet in source_packets if packet.get("query")
            ]
            reused = False
        retrieval_ms = _elapsed_ms(retrieval_started_at)

        search_errors = [
            str(packet.get("error") or "").strip()
            for packet in source_packets
            if str(packet.get("error") or "").strip()
        ]
        if search_errors:
            document_name = "PPT" if doc_kind == "ppt" else "Word 文档"
            return {
                "topic": topic,
                "focus": focus,
                "clarification_mode": "task",
                "clarification_message": (
                    f"《{topic}》{document_name}的主题和交付范围已明确，但资料检索暂时不可用："
                    f"{search_errors[0]}。\n\n"
                    "你可以直接：上传文件或粘贴资料链接；回复“重试检索”；"
                    "或确认先制作不依赖实时数据的说明版。"
                ),
                "stage_timings_ms": {"retrieval": retrieval_ms},
            }

        synthesis_started_at = perf_counter()
        output_format = "pptx" if doc_kind == "ppt" else "docx"
        structure = self._synthesize_office_structure(
            topic,
            source_packets,
            output_format,
            focus,
            document_intent,
            semantic_plan,
            user_input,
        )
        synthesis_ms = _elapsed_ms(synthesis_started_at)

        if doc_kind == "ppt":
            slides = structure.get("slides") or structure.get("sections") or []
            slides = self._normalize_ppt_sections(topic, slides, focus, source_packets)
            slides = self._ensure_requested_ppt_length(
                topic,
                slides,
                user_input,
                source_packets,
            )
            quality_issues = self._validate_ppt_plan(
                topic=topic,
                user_input=user_input,
                slides=slides,
                source_packets=source_packets,
            )
            if quality_issues:
                return self._build_quality_clarification_payload(
                    topic=topic,
                    focus=focus,
                    doc_kind=doc_kind,
                    quality_issues=quality_issues,
                    user_input=user_input,
                )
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
            quality_issues = self._validate_docx_plan(
                topic=topic,
                structure=structure,
                source_packets=source_packets,
            )
            if quality_issues:
                return self._build_quality_clarification_payload(
                    topic=topic,
                    focus=focus,
                    doc_kind=doc_kind,
                    quality_issues=quality_issues,
                    user_input=user_input,
                )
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
                "document_intent": document_intent,
                "semantic_plan": semantic_plan,
            },
            "document_intent": document_intent,
            "semantic_plan": semantic_plan,
        }

    @staticmethod
    def _build_incomplete_annual_scope_clarification(
        user_input: str,
        topic: str,
        doc_kind: str,
    ) -> str:
        """Do not silently treat an in-progress year as a completed annual report."""
        match = re.search(r"\b(20\d{2})\s*年度", user_input)
        if not match:
            return ""
        requested_year = int(match.group(1))
        today = date.today()
        ytd_pattern = r"(?:截至目前|截至今日|年初至今|YTD|截至\d{1,2}月)"
        has_ytd_scope = bool(re.search(ytd_pattern, user_input))
        if requested_year != today.year or today.month == 12 or has_ytd_scope:
            return ""
        noun = "PPT" if doc_kind == "ppt" else "报告"
        return (
            f"{requested_year} 年还未结束，不能把它当作完整年度数据来制作《{topic}》{noun}。\n\n"
            "请直接回复一个选项：\n"
            f"1. 做 {requested_year} 年截至目前的数据版；\n"
            f"2. 做 2025 全年与 {requested_year} 年截至目前的对比版；\n"
            f"3. 做 {requested_year} 年展望版。\n\n"
            "我会按你的选择补充数据、生成 12 页计划，再请你确认。"
        )

    @staticmethod
    def _build_quality_clarification_payload(
        *,
        topic: str,
        focus: str,
        doc_kind: str,
        quality_issues: list[str],
        user_input: str,
    ) -> dict:
        """Turn quality failures into a persistent ambiguity-resolution task."""
        document_name = "PPT" if doc_kind == "ppt" else "Word 文档"
        reasons: list[str] = []
        if any("可用资料" in issue for issue in quality_issues):
            reasons.append("当前检索到的可靠资料不足")
        if any("有效信息不足" in issue for issue in quality_issues):
            reasons.append("部分计划章节缺少可核验的指标、案例或方法说明")
        if any("正文少于" in issue or "章节数量少于" in issue for issue in quality_issues):
            reasons.append("当前正文量未达到可交付文档的最低基线")
        if any("无效网页内容" in issue for issue in quality_issues):
            reasons.append("部分检索结果属于无效网页内容，不能作为文档依据")
        if not reasons:
            reasons.append("当前资料还不足以支撑一份可靠的成品")
        if ConversationAgent._has_explicit_document_scope(user_input):
            next_step = (
                "主题、范围和页数已经明确。我没有检索到足够可核验的公开资料，"
                "因此暂不能把它包装成“数据支撑”的成品。\n\n"
                "请直接选择一种继续方式：提供可优先使用的资料或链接；"
                "确认先制作不依赖量化数据的说明版；或稍后重试检索。"
            )
        else:
            next_step = (
                "请补充一个方向后继续：时间范围与受众（例如“2025 年度、面向投资者、10 页”）；"
                "可优先使用的资料或链接；或确认先制作不依赖量化数据的说明稿。"
            )
        return {
            "topic": topic,
            "focus": focus,
            "clarification_mode": "task",
            "clarification_message": (
                f"《{topic}》{document_name}的当前资料还不足以支撑可靠成品："
                f"{'；'.join(reasons)}。\n\n"
                f"{next_step}"
            ),
            "quality_issues": quality_issues,
        }

    @staticmethod
    def _has_explicit_document_scope(user_input: str) -> bool:
        """Recognize a complete delivery brief so evidence gaps are not mislabelled as ambiguity."""
        text = user_input or ""
        has_timeframe = bool(
            re.search(r"(?:19|20)\d{2}\s*(?:[-—至到/]\s*(?:19|20)?\d{2})?\s*年?", text)
        )
        has_audience = bool(re.search(r"面向\s*[^，。；、\s]{2,20}", text))
        has_page_count = bool(re.search(r"\d{1,2}\s*(?:页|页PPT|张)", text, flags=re.IGNORECASE))
        return has_timeframe and has_audience and has_page_count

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
        error = str(payload.get("error") or "").strip()
        if error:
            orchestrator = Orchestrator()
            task = orchestrator.start_ambiguity_document(
                user_input=user_input,
                ambiguities=[error],
            )
            orchestrator.fail_task(task.task_id, error)
            self._register_document_orchestrator(task.task_id, orchestrator)
            message = Message(
                role="assistant",
                content=error,
                metadata={
                    "response_ms": _elapsed_ms(response_started_at),
                    "task_event": self._office_task_runner().build_inflight_office_task_event(
                        doc_kind,
                        topic,
                        focus,
                        "failed",
                        error,
                        error=error,
                        user_input=user_input,
                        job_id=task.task_id,
                    ),
                    "task_snapshot": orchestrator.snapshot_task(task.task_id),
                },
            )
            session.messages.append(message)
            session.status = SessionStatus.ERROR
            session.touch()
            return error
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

    def _create_office_pending_message(
        self,
        *,
        orchestrator: Orchestrator | None = None,
        task_id: str | None = None,
        **kwargs,
    ) -> Message:
        doc_kind = str(kwargs["doc_kind"])
        topic = str(kwargs["topic"])
        compose_payload = dict(kwargs["compose_payload"])
        compose_tool = str(compose_payload.pop("_compose_tool", "") or "")
        if not compose_tool:
            compose_tool = (
                "create_presentation_from_outline"
                if doc_kind == "ppt"
                else "render_document_template"
            )
        action = Action(
            tool_name=compose_tool,
            action_type=ActionType.WRITE,
            description=f"生成《{topic}》{'PPT' if doc_kind == 'ppt' else 'Word 报告'}",
            params=compose_payload,
        )
        if orchestrator is not None and task_id:
            task = orchestrator.replace_ambiguity_with_planned_document(
                task_id,
                user_input=str(kwargs["user_input"]),
                action=action,
                plan_display=str(kwargs["plan_display"]),
                expected_output=f"{topic}.{'pptx' if doc_kind == 'ppt' else 'docx'}",
            )
        else:
            orchestrator = Orchestrator()
            task = orchestrator.start_planned_document(
                user_input=str(kwargs["user_input"]),
                action=action,
                plan_display=str(kwargs["plan_display"]),
                expected_output=f"{topic}.{'pptx' if doc_kind == 'ppt' else 'docx'}",
            )
        self._register_document_orchestrator(task.task_id, orchestrator)
        return self._office_task_runner().create_office_pending_message(
            **kwargs,
            orchestrator_task_id=task.task_id,
            task_snapshot=orchestrator.snapshot_task(task.task_id),
            confirmation_request=task.confirmation_request.model_dump(),
        )

    def _create_office_clarification_message(
        self,
        *,
        doc_kind: str,
        topic: str,
        focus: str,
        clarification_message: str,
        original_user_input: str,
        response_started_at: float,
        orchestrator: Orchestrator | None = None,
        task_id: str | None = None,
    ) -> Message:
        noun = "PPT" if doc_kind == "ppt" else "Word 报告"
        if orchestrator is not None and task_id:
            task = orchestrator.get_task(task_id)
            if task is None:
                raise ValueError(f"Task {task_id} not found")
        else:
            orchestrator = Orchestrator()
            task = orchestrator.start_ambiguity_document(
                user_input=original_user_input,
                ambiguities=[clarification_message],
            )
        self._register_document_orchestrator(task.task_id, orchestrator)
        task_event = {
            "task_id": task.task_id,
            "status": "awaiting_confirm",
            "task_type": f"资料增强型{noun}需求确认",
            "runtime_mode": "document",
            "execution_path": "research_then_document",
            "message": "需要先补充具体修改方向。",
            "steps": [{"label": "确认主题与范围", "status": "active"}],
            "confirmation_request": task.confirmation_request.model_dump(mode="json"),
            "task_snapshot": orchestrator.snapshot_task(task.task_id),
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
                "task_event": task_event,
                "document_task": {
                    "orchestrator_task_id": task.task_id,
                    "task_snapshot": orchestrator.snapshot_task(task.task_id),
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
        payload = pending_message.metadata.get("document_task") or {}
        task_id = str(payload.get("orchestrator_task_id", ""))
        orchestrator = self._resolve_document_orchestrator(task_id, payload.get("task_snapshot"))
        return self._office_task_runner().complete_pending_office_task(
            session,
            pending_message,
            response_started_at,
            orchestrator=orchestrator,
        )

    def complete_document_task(
        self,
        session: Session,
        pending_message: Message,
        response_started_at: float,
        *,
        confirmed: bool,
        user_input: str,
    ) -> Message:
        """Complete one persisted document task regardless of its adapter.

        The channel layer calls this single seam.  Tool-backed writes and Office
        writes share the same persisted task and Orchestrator gate; adapter
        selection is private to the runtime boundary.
        """
        payload = pending_message.metadata.get("document_task") or {}
        if payload.get("tool_calls"):
            self._complete_document_task(session, user_input, response_started_at)
            return session.messages[-1]

        task_message = (
            self.complete_pending_office_task(session, pending_message, response_started_at)
            if confirmed
            else self.reject_pending_office_task(pending_message, response_started_at)
        )
        session.messages.append(task_message)
        return task_message

    def stream_document_task(
        self,
        session: Session,
        pending_message: Message,
        response_started_at: float,
        *,
        confirmed: bool,
        user_input: str,
    ):
        """Stream the one document-task runtime seam used by API channels."""
        payload = pending_message.metadata.get("document_task") or {}
        if payload.get("tool_calls"):
            reply, _results = self._complete_document_task(session, user_input, response_started_at)
            task_event = (session.messages[-1].metadata or {}).get("task_event")
            if task_event:
                yield f"\0TASK_EVENT:{json.dumps(task_event, ensure_ascii=False)}\0"
            yield reply
            yield "\0DONE\0"
            return

        if confirmed:
            yield from self.stream_complete_pending_office_task(
                session, pending_message, response_started_at
            )
            return

        task_message = self.reject_pending_office_task(pending_message, response_started_at)
        session.messages.append(task_message)
        task_event = json.dumps(task_message.metadata["task_event"], ensure_ascii=False)
        yield f"\0TASK_EVENT:{task_event}\0"
        yield task_message.content
        yield "\0DONE\0"

    def reject_pending_office_task(
        self,
        pending_message: Message,
        response_started_at: float,
    ) -> Message:
        payload = pending_message.metadata.get("document_task") or {}
        task_id = str(payload.get("orchestrator_task_id", ""))
        orchestrator = self._resolve_document_orchestrator(task_id, payload.get("task_snapshot"))
        return self._office_task_runner().reject_pending_office_task(
            pending_message,
            response_started_at,
            orchestrator=orchestrator,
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

    def stream_complete_pending_office_task(self, session, pending_message, response_started_at):
        payload = pending_message.metadata.get("document_task") or {}
        task_id = str(payload.get("orchestrator_task_id", ""))
        yield from self._office_task_runner().stream_complete_pending_office_task(
            session,
            pending_message,
            response_started_at,
            orchestrator=self._resolve_document_orchestrator(task_id, payload.get("task_snapshot")),
        )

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
        from packages.agent_core.tools.builtin import (
            create_presentation_from_outline,
            render_document_template,
        )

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
            (compose_payload or {}).get("title") or (compose_payload or {}).get("topic") or topic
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
        document_intent: dict | None = None,
        semantic_plan: dict | None = None,
    ) -> list[dict]:
        queries = list((semantic_plan or {}).get("queries") or [])
        if not queries:
            queries = self._build_fallback_office_queries(
                topic,
                user_input,
                focus,
                document_intent,
            )
        packets = []
        tool_func = get_tool_func("web_search")
        for item in queries:
            result = tool_func(item["query"], max_results=5) if tool_func else {"results": []}
            packets.append(
                {
                    "angle": item["angle"],
                    "query": item["query"],
                    "results": result.get("results") or [],
                    "error": result.get("error"),
                }
            )
        return packets

    def _build_fallback_office_queries(
        self,
        topic: str,
        user_input: str,
        focus: str,
        document_intent: dict | None = None,
    ) -> list[dict]:
        is_technical_tutorial = (document_intent or {}).get(
            "request_kind"
        ) == "technical_tutorial" or self._is_tutorial_request(topic, user_input)
        if is_technical_tutorial:
            if "halcon" in topic.lower():
                return [
                    {"angle": "官方入门", "query": f"{topic} 官方文档 快速入门 教程"},
                    {"angle": "核心操作", "query": f"{topic} HDevelop 图像读取 预处理 分割 教程"},
                    {"angle": "练习案例", "query": f"{topic} 测量 匹配 示例 项目 官方"},
                ]
            return [
                {"angle": "技术分类", "query": f"{topic} 技术分类 检测方法 原理"},
                {"angle": "标准资料", "query": f"{topic} 国家标准 行业标准 技术规范"},
                {"angle": "工程应用", "query": f"{topic} 机器视觉 无损检测 工程应用"},
            ]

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
        document_intent: dict | None = None,
        semantic_plan: dict | None = None,
        user_input: str = "",
    ) -> dict:
        if output_format == "pptx":
            composed = self._compose_source_backed_ppt_with_llm(
                topic=topic,
                source_packets=source_packets,
                semantic_plan=semantic_plan,
                user_input=user_input,
            )
            if composed is not None:
                return composed
        return self._build_fallback_office_structure(
            topic,
            source_packets,
            output_format,
            focus,
            document_intent,
            semantic_plan,
            user_input,
        )

    def _compose_source_backed_ppt_with_llm(
        self,
        *,
        topic: str,
        source_packets: list[dict],
        semantic_plan: dict | None,
        user_input: str,
    ) -> dict | None:
        """Turn retrieved evidence into a deck, instead of repeating raw snippets.

        The model is deliberately a bounded composition role: it receives only
        source packets, returns JSON, and cannot search or add outside facts.
        A deterministic fallback remains for deployments without an LLM.
        """
        client = getattr(self, "client", None)
        model = getattr(self, "model", None)
        if client is None or not model:
            return None

        evidence: list[dict[str, str]] = []
        for record in self._collect_presentation_evidence_records(source_packets, topic=topic):
            evidence.append(record)
        if len(evidence) < 5:
            return None

        requested = re.search(r"(?<!第)(\d{1,2})\s*页", user_input or "")
        content_pages = min(14, max(5, int(requested.group(1)) - 1)) if requested else 8
        sections = [
            str(item.get("title") or "") for item in (semantic_plan or {}).get("sections", [])
        ]
        sources = json.dumps(evidence[:14], ensure_ascii=False)
        prompt = (
            "你是投资研究PPT内容编辑。只依据下面的已检索来源写中文 JSON，不得补充来源中没有的"
            "事实、数字、日期或投资建议。不要复述网页导航、免责声明或原始长段落。\n"
            f"主题：{topic}\n受众与要求：{user_input}\n"
            f"目标：{content_pages} 页内容页（封面由系统另加）。\n"
            f"建议章节：{sections}\n"
            "输出严格为 JSON 对象：{title, subtitle, slides}。slides 必须恰好为目标页数；每页含"
            "title、key_message、body、items、layout、source、speaker_notes、chart。"
            "body 为 100-220 个中文字符"
            "的完整分析；items 为 3-4 条，每条写‘事实/数据 + 对投资者的含义’，不能是空泛口号；"
            "layout 只能是 statement、kpi、comparison、timeline、matrix、system、closing；"
            "每页 source"
            "写‘来源：S1、S2’形式。至少两页带 metrics（数组，value 与 label），但只有来源明确给出"
            "数值时才能填。若来源有两组可比数值，至少一页 chart，包含 title、series_name、"
            "categories（2-8项字符串）和 values（等长数字数组）。不要写‘资料不足’、"
            "‘聚焦可量化价值’或‘需补充资料’。\n"
            f"来源：{sources}"
        )
        try:
            # Deck composition is an optional enhancement: do not let a slow
            # long-form model response hold the document task hostage.  The
            # source-backed fallback below is deliberately complete enough to
            # deliver an A-share deck without this model pass.
            request_client = (
                client.with_options(timeout=30, max_retries=0)
                if hasattr(client, "with_options")
                else client
            )
            response = request_client.chat.completions.create(
                model=model,
                messages=[{"role": "system", "content": prompt}],
                max_tokens=4000,
                **self._completion_options(temperature=0.15),
            )
            raw = str(response.choices[0].message.content or "").strip()
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE)
            if not raw.startswith("{"):
                start, end = raw.find("{"), raw.rfind("}")
                if start >= 0 and end > start:
                    raw = raw[start : end + 1]
            candidate = json.loads(raw)
        except Exception:
            return None

        raw_slides = candidate.get("slides") if isinstance(candidate, dict) else None
        if not isinstance(raw_slides, list) or len(raw_slides) != content_pages:
            return None
        slides = [
            self._normalize_composed_ppt_slide(item, evidence, index)
            for index, item in enumerate(raw_slides)
            if isinstance(item, dict)
        ]
        if len(slides) != content_pages:
            return None
        if not all(
            isinstance(item, dict) and self._is_substantive_ppt_slide(item) for item in slides
        ):
            return None
        return {
            "title": str(candidate.get("title") or topic),
            "subtitle": str(candidate.get("subtitle") or "基于公开资料整理"),
            "slides": slides,
        }

    def _normalize_composed_ppt_slide(
        self,
        slide: dict,
        evidence: list[dict[str, str]],
        index: int,
    ) -> dict:
        """Repair harmless JSON omissions without adding facts to a model draft."""
        normalized = dict(slide)
        body = str(normalized.get("body") or "").strip()
        items = normalized.get("items")
        if not isinstance(items, list) or len(items) < 3:
            items = self._source_sentences(body)[:3]
        normalized["items"] = items
        metrics = normalized.get("metrics")
        if not isinstance(metrics, list):
            metrics = []
        normalized["metrics"] = metrics
        is_kpi = str(normalized.get("layout") or "").lower() == "kpi"
        if is_kpi and not self._has_supported_kpi_metrics(metrics):
            normalized["layout"] = "three_forces"
        if len(str(normalized.get("key_message") or "").strip()) < 12:
            normalized["key_message"] = self._source_sentences(body)[0] if body else ""
        source = str(normalized.get("source") or "").strip()
        if not source.startswith("来源：S"):
            source = f"来源：{evidence[index % len(evidence)]['id']}"
        normalized["source"] = source
        return normalized

    @staticmethod
    def _has_supported_kpi_metrics(metrics: object) -> bool:
        """KPI cards require at least two labelled, sourced values."""
        if not isinstance(metrics, list) or len(metrics) < 2:
            return False
        return all(
            isinstance(item, dict)
            and str(item.get("value") or "").strip()
            and str(item.get("label") or "").strip()
            for item in metrics[:3]
        )

    def _collect_presentation_evidence_records(
        self,
        source_packets: list[dict],
        *,
        topic: str = "",
    ) -> list[dict[str, str]]:
        records: list[dict[str, str]] = []
        seen_urls: set[str] = set()
        seen_snippets: list[str] = []
        for packet in source_packets:
            for result in packet.get("results") or []:
                snippet = self._sanitize_source_snippet(
                    " ".join(str(result.get(key) or "") for key in ("title", "snippet"))
                )
                url = str(result.get("url") or "").strip()
                if not self._is_usable_presentation_evidence(snippet, url):
                    continue
                if self._is_a_share_market_topic(topic) and not self._is_a_share_market_evidence(
                    snippet
                ):
                    continue
                canonical_url = self._canonical_evidence_url(url)
                if (canonical_url and canonical_url in seen_urls) or any(
                    self._evidence_text_similarity(snippet, previous) >= 0.995
                    for previous in seen_snippets
                ):
                    continue
                if canonical_url:
                    seen_urls.add(canonical_url)
                seen_snippets.append(snippet)
                records.append(
                    {
                        "id": f"S{len(records) + 1}",
                        "title": self._sanitize_source_snippet(str(result.get("title") or ""))[:80],
                        "url": url[:180],
                        "snippet": snippet[:900],
                    }
                )
        # When composition falls back to deterministic assembly, leading with
        # records that contain labelled market facts makes the opening pages
        # evidence-led instead of reflecting search-engine result order.
        if self._is_a_share_market_topic(topic):
            records.sort(key=self._a_share_evidence_score, reverse=True)
        return records

    @staticmethod
    def _canonical_evidence_url(url: str) -> str:
        parsed = urlparse(url.strip())
        return urlunparse(
            (parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/"), "", "", "")
        )

    @staticmethod
    def _evidence_text_similarity(left: str, right: str) -> float:
        """Jaccard similarity over CJK/Latin bigrams, suitable for duplicate snippets."""

        def bigrams(text: str) -> set[str]:
            normalized = re.sub(r"[^\w\u4e00-\u9fff]+", "", text.lower())
            if len(normalized) < 2:
                return {normalized} if normalized else set()
            return {normalized[index : index + 2] for index in range(len(normalized) - 1)}

        left_bigrams, right_bigrams = bigrams(left), bigrams(right)
        if not left_bigrams or not right_bigrams:
            return 0.0
        return len(left_bigrams & right_bigrams) / len(left_bigrams | right_bigrams)

    @staticmethod
    def _is_a_share_market_topic(topic: str) -> bool:
        normalized = re.sub(r"\s+", "", topic or "").lower()
        return "a股" in normalized or "沪深股市" in normalized

    @staticmethod
    def _is_a_share_market_evidence(snippet: str) -> bool:
        """Keep a market deck anchored to mainland-China market evidence.

        Generic world-exchange tables commonly include words such as ``市值``
        and ``上市公司``.  Those terms alone are not enough to support an A-share
        claim, so require a direct mainland-market or regulator signal.
        """
        normalized = re.sub(r"\s+", "", snippet or "").lower()
        signals = (
            "a股",
            "沪深",
            "上证",
            "深证",
            "上交所",
            "深交所",
            "证监会",
            "北向资金",
            "两融",
            "沪深港通",
            "新国九条",
            "中国资本市场",
        )
        return any(signal in normalized for signal in signals)

    def _a_share_evidence_score(self, record: dict[str, str]) -> int:
        snippet = str(record.get("snippet") or "")
        metrics = self._extract_metrics_from_evidence(snippet)
        signals = ("a股", "沪深", "上证", "深证", "证监会", "北向", "两融", "分红", "回购")
        return len(metrics) * 10 + sum(signal in snippet.lower() for signal in signals)

    def _is_usable_presentation_evidence(self, snippet: str, url: str) -> bool:
        if len(snippet) < 80 or self._is_low_signal_source_sentence(snippet):
            return False
        if self._contains_scraped_noise(snippet) or self._is_low_signal_source_url(url):
            return False
        rejected_markers = ("市场分析 ##", "财经头条", "新浪财经")
        return not any(marker in snippet.lower() for marker in rejected_markers)

    @staticmethod
    def _is_substantive_ppt_slide(slide: dict) -> bool:
        body = str(slide.get("body") or "").strip()
        items = slide.get("items")
        key_message = str(slide.get("key_message") or "").strip()
        source = str(slide.get("source") or "").strip()
        prohibited = ("资料不足", "聚焦可量化价值", "关键指标")
        return (
            len(body) >= 80
            and len(key_message) >= 12
            and isinstance(items, list)
            and len(items) >= 3
            and source.startswith("来源：S")
            and not any(marker in f"{body}{key_message}" for marker in prohibited)
        )

    def _build_fallback_office_structure(
        self,
        topic: str,
        source_packets: list[dict],
        output_format: str,
        focus: str,
        document_intent: dict | None = None,
        semantic_plan: dict | None = None,
        user_input: str = "",
    ) -> dict:
        evidence = self._collect_evidence_points(source_packets, topic=topic)
        if output_format == "pptx":
            if self._is_a_share_market_topic(topic):
                market_structure = self._build_source_backed_market_ppt(
                    topic,
                    source_packets,
                    semantic_plan,
                    user_input,
                )
                if market_structure is not None:
                    return market_structure
                # A generic slide template can make a single A-share search hit
                # look like a complete market study.  Leave the deck empty so
                # the existing plan-quality gate requests more evidence instead.
                return {"title": topic, "subtitle": "待补充可核验资料", "slides": []}
            if self._is_tutorial_request(topic):
                structure = self._structure_for_tutorial_pptx(topic, evidence)
            else:
                structure = self._structure_for_pptx(topic, evidence)
            return self._apply_semantic_section_plan(structure, evidence, "slides", semantic_plan)
        if (document_intent or {}).get("request_kind") == "technical_tutorial":
            structure = self._structure_for_technical_docx(topic, evidence)
        else:
            structure = self._structure_for_docx(topic, evidence)
        return self._apply_semantic_section_plan(structure, evidence, "sections", semantic_plan)

    def _build_source_backed_market_ppt(
        self,
        topic: str,
        source_packets: list[dict],
        semantic_plan: dict | None,
        user_input: str,
    ) -> dict | None:
        """A safe no-model fallback for A-share research decks.

        It deliberately uses source sentences rather than generic filler.  The
        model composition path above is richer, but a temporary model failure
        must never downgrade the user to a deck of scraped fragments.
        """
        normalized_topic = re.sub(r"\s+", "", topic or "").lower()
        if "a股" not in normalized_topic and "沪深股市" not in normalized_topic:
            return None
        records = [
            record
            for record in self._collect_presentation_evidence_records(source_packets, topic=topic)
            if len(self._source_sentences(record["snippet"])) >= 2
        ]
        if len(records) < 5:
            return None
        titles = [
            "市场表现与交易活跃度",
            "资金面与机构化进程",
            "估值与风险偏好",
            "政策与监管框架",
            "上市公司质量与回报",
            "行业结构与增长线索",
            "融资与并购重组",
            "跨境开放与资金配置",
            "宏观变量与情景跟踪",
            "风险提示与监测指标",
            "投资者观察清单",
        ]
        planned_titles = [
            str(item.get("title") or "") for item in (semantic_plan or {}).get("sections", [])
        ]
        for index, title in enumerate(planned_titles):
            if title:
                titles[index] = title
        layouts = ["statement", "kpi", "comparison", "timeline", "matrix", "system"]
        requested = re.search(r"(?<!第)(\d{1,2})\s*页", user_input or "")
        content_pages = min(14, max(5, int(requested.group(1)) - 1)) if requested else 8
        # A fallback must not stretch a thin evidence set by cycling the same
        # snippets across pages. The quality gate will request more sources.
        if len(records) < content_pages:
            return None
        slides = []
        for index, title in enumerate(titles[:content_pages]):
            primary = records[index % len(records)]
            secondary = records[(index + 1) % len(records)]
            sentences = self._source_sentences(primary["snippet"])
            secondary_sentences = self._source_sentences(secondary["snippet"])
            selected = (sentences + secondary_sentences)[:4]
            body = "。".join(selected[:3]).strip("。") + "。"
            if len(body) < 100 and len(selected) > 3:
                body += selected[3].strip("。") + "。"
            items = [sentence.strip("。") for sentence in selected[:3]]
            if len(items) < 3 or len(body) < 100:
                return None
            metrics = self._extract_metrics_from_evidence(body) if index in (0, 1, 4) else []
            layout = layouts[index % len(layouts)]
            # A KPI page is only meaningful when the research actually supplied
            # comparable, sourced values. Never render the template's default
            # "关键指标" cards as a substitute for missing data.
            if layout == "kpi" and not self._has_supported_kpi_metrics(metrics):
                layout = "three_forces"
            elif layout != "kpi" and self._has_supported_kpi_metrics(metrics):
                layout = "kpi"
            source = (
                f"来源：{primary['id']}《{primary['title']}》；"
                f"{secondary['id']}《{secondary['title']}》"
            )
            slides.append(
                {
                    "title": title,
                    "key_message": items[0],
                    "body": body,
                    "items": items,
                    "layout": layout,
                    "metrics": metrics,
                    "source": source,
                    "speaker_notes": body,
                }
            )
        return {"title": topic, "subtitle": "基于公开资料整理", "slides": slides}

    @staticmethod
    def _source_sentences(text: str) -> list[str]:
        parts = [
            part.strip(" ，。；;：:") for part in re.split(r"[。；;]\s*", text) if part.strip()
        ]
        return [part for part in parts if len(part) >= 24][:5]

    @staticmethod
    def _apply_semantic_section_plan(
        structure: dict,
        evidence: list[str],
        item_key: str,
        semantic_plan: dict | None,
    ) -> dict:
        """Use LLM-planned headings while keeping every body deterministic and evidenced."""
        planned_sections = list((semantic_plan or {}).get("sections") or [])
        items = list(structure.get(item_key) or [])
        if not planned_sections or not items or not evidence:
            return structure
        for index, item in enumerate(items):
            if index >= len(planned_sections):
                break
            planned = planned_sections[index]
            title = str(planned.get("title") or "").strip()
            if title:
                item["title"] = title
                item["body"] = evidence[index % len(evidence)]
        structure[item_key] = items
        return structure

    def _structure_for_technical_docx(self, topic: str, evidence: list[str]) -> dict:
        """Build a technical explainer with evidence-grounded, non-market sections."""
        from datetime import date

        section_titles = [
            "主题范围与检测对象",
            "常见缺陷类型与表征",
            "检测方法与适用条件",
            "方法选型与实施要点",
            "结论与核验边界",
        ]
        sections = [
            {"title": title, "body": evidence[index]}
            for index, title in enumerate(section_titles)
            if index < len(evidence)
        ]
        summary = evidence[0] if evidence else "资料不足：未检索到可核验的技术资料。"
        findings = [f"{index + 1}. {item[:120]}" for index, item in enumerate(evidence[:5])]
        return {
            "title": topic,
            "subtitle": "基于公开技术资料整理",
            "summary": summary,
            "key_findings": "\n".join(findings) or "资料不足：尚无可复核证据。",
            "next_steps": "核验产品材料、缺陷定义与检测阈值后，再用于具体工程选型。",
            "date": date.today().isoformat(),
            "prepared_for": "内部参考",
            "sections": sections,
        }

    @staticmethod
    def _is_tutorial_request(topic: str, user_input: str = "") -> bool:
        text = f"{topic} {user_input}".lower()
        return any(marker in text for marker in _TUTORIAL_REQUEST_MARKERS)

    def _structure_for_tutorial_pptx(self, topic: str, evidence: list[str]) -> dict:
        """Build a technical learning deck only from tutorial-specific evidence."""
        if len(evidence) < 4:
            return {
                "title": topic,
                "subtitle": "待补充官方技术资料",
                "slides": [
                    {
                        "title": f"{topic}资料缺口",
                        "body": "资料不足：未收集到足够的技术教程证据，暂不生成入门教学内容。",
                        "layout": "statement",
                    },
                    {
                        "title": "下一步",
                        "body": "请补充官方文档、产品手册或可公开访问的技术教程链接后重新生成。",
                        "layout": "closing",
                    },
                ],
            }

        titles = [
            f"{topic}学习目标",
            "开发环境与核心对象",
            "图像读取与预处理",
            "分割、测量与匹配",
            "练习路径与下一步",
        ]
        layouts = ["statement", "system", "timeline", "matrix", "closing"]
        slides = []
        for index, title in enumerate(titles):
            slides.append(
                {
                    "title": title,
                    "body": evidence[index],
                    "layout": layouts[index],
                    "key_message": "本页内容基于已检索到的技术资料整理。",
                }
            )
        return {"title": topic, "subtitle": "基于技术资料整理", "slides": slides}

    def _structure_for_pptx(self, topic: str, evidence: list[str]) -> dict:
        """为 PPT 结构化内容"""
        slides = []

        # 分类证据
        data_evidence = [
            e for e in evidence if any(kw in e for kw in ["%", "万", "亿", "增长", "下降", "提升"])
        ]
        case_evidence = [
            e for e in evidence if any(kw in e for kw in ["案例", "例如", "比如", "具体"])
        ]
        mechanism_evidence = [
            e
            for e in evidence
            if any(kw in e for kw in ["机制", "原理", "流程", "方法", "策略", "步骤"])
        ]

        # 第1页：概述
        overview_body = (
            evidence[0] if evidence else "资料不足：未检索到可用于支撑该主题概述的公开证据。"
        )
        slides.append(
            {
                "title": f"{topic}概述",
                "body": overview_body,
                "layout": "statement",
                "key_message": "本页内容基于已检索到的资料整理。",
            }
        )

        # 第2页：关键数据（如果有数据证据）
        if data_evidence:
            slides.append(
                {
                    "title": f"{topic}关键数据",
                    "body": data_evidence[0],
                    "layout": "kpi",
                    "metrics": self._extract_metrics_from_evidence(data_evidence[0]),
                }
            )
        else:
            # Do not manufacture KPI values when retrieval produced no data.
            slides.append(
                {
                    "title": f"{topic}数据缺口",
                    "body": (
                        "资料不足：未检索到可复核的量化指标，"
                        "需补充权威统计或用户提供的数据后再形成数据页。"
                    ),
                    "layout": "kpi",
                    "metrics": [],
                }
            )

        # 第3页：应用案例（如果有案例证据）
        if case_evidence:
            slides.append(
                {
                    "title": f"{topic}应用案例",
                    "body": case_evidence[0],
                    "layout": "section",
                }
            )
        else:
            slides.append(
                {
                    "title": f"{topic}应用场景",
                    "body": "资料不足：未检索到可核验的行业案例，暂不对具体应用场景作事实性判断。",
                    "layout": "section",
                }
            )

        # 第4页：实施机制（如果有机制证据）
        if mechanism_evidence:
            slides.append(
                {
                    "title": f"{topic}实施机制",
                    "body": mechanism_evidence[0],
                    "layout": "system",
                }
            )
        else:
            slides.append(
                {
                    "title": f"{topic}落地路径",
                    "body": (
                        "资料不足：未检索到可复核的实施方法或案例，需补充一手资料后形成落地路径。"
                    ),
                    "layout": "system",
                }
            )

        # 第5页：只保留资料中实际出现的观察，避免凭空编造“机会/挑战”两栏。
        observation_body = (
            evidence[-2] if len(evidence) > 1 else "资料不足：当前证据不足以形成可交付的关键观察。"
        )
        slides.append(
            {
                "title": f"{topic}关键观察",
                "body": observation_body,
                "layout": "section",
            }
        )

        # 第6页：结论
        conclusion_body = (
            evidence[-1]
            if evidence
            else "结论待补充：请先提供或检索足够的可核验证据，再形成行动建议。"
        )
        slides.append(
            {
                "title": "总结与展望",
                "body": conclusion_body,
                "layout": "closing",
                "key_message": "请依据资料范围和业务场景决定后续行动。",
            }
        )

        return {"title": topic, "subtitle": "基于公开资料整理", "slides": slides}

    def _structure_for_docx(self, topic: str, evidence: list[str]) -> dict:
        """为 Word 结构化内容，返回符合模板字段要求的数据"""
        from datetime import date

        sections = []

        # 分类证据
        data_evidence = [
            e for e in evidence if any(kw in e for kw in ["%", "万", "亿", "增长", "下降", "提升"])
        ]
        case_evidence = [
            e for e in evidence if any(kw in e for kw in ["案例", "例如", "比如", "具体"])
        ]
        mechanism_evidence = [
            e
            for e in evidence
            if any(kw in e for kw in ["机制", "原理", "流程", "方法", "策略", "步骤"])
        ]

        # 概述
        overview_body = (
            evidence[0] if evidence else "资料不足：未检索到可用于支撑该主题概述的公开证据。"
        )
        sections.append(
            {
                "title": "概述",
                "body": overview_body,
            }
        )

        # 关键数据
        if data_evidence:
            sections.append(
                {
                    "title": "关键数据",
                    "body": "\n\n".join(data_evidence[:3]),
                }
            )

        # 应用案例
        if case_evidence:
            sections.append(
                {
                    "title": "应用案例",
                    "body": "\n\n".join(case_evidence[:3]),
                }
            )

        # 实施机制
        if mechanism_evidence:
            sections.append(
                {
                    "title": "实施机制",
                    "body": "\n\n".join(mechanism_evidence[:2]),
                }
            )

        # 总结
        conclusion_body = (
            evidence[-1]
            if evidence
            else "结论待补充：请先提供或检索足够的可核验证据，再形成行动建议。"
        )
        sections.append(
            {
                "title": "总结",
                "body": conclusion_body,
            }
        )

        # 生成关键发现（从证据中提取要点）
        key_findings = []
        for i, e in enumerate(evidence[:5]):
            # 提取每段证据的核心要点
            if len(e) > 20:
                key_findings.append(f"{i + 1}. {e[:100]}...")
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
        if self._contains_scraped_noise(evidence):
            return []
        metrics = []
        # 提取百分比
        import re

        percent_matches = list(re.finditer(r"(\d+(?:\.\d+)?)\s*%", evidence))
        metric_labels = (
            "增长率",
            "增长",
            "下降",
            "提升",
            "占比",
            "渗透率",
            "准确率",
            "效率",
            "节省",
        )
        for match in percent_matches[:3]:
            context = evidence[max(0, match.start() - 24) : match.end() + 12]
            label = next((item for item in metric_labels if item in context), None)
            if label is None:
                continue
            metrics.append(
                {
                    "value": f"{match.group(1)}%",
                    "label": label,
                    "detail": "根据公开资料",
                }
            )

        # 提取大数字
        large_matches = list(re.finditer(r"(\d+(?:\.\d+)?)\s*((?:万|亿)(?:亿元|元)?)", evidence))
        market_metric_labels = (
            "成交额",
            "总市值",
            "市值",
            "分红",
            "回购",
            "融资",
            "营收",
            "净利润",
            "IPO",
            "ETF",
            "上市公司",
        )
        for match in large_matches[:2]:
            context = evidence[max(0, match.start() - 24) : match.start()]
            labels_in_context = [item for item in market_metric_labels if item in context]
            label = (
                max(
                    labels_in_context,
                    key=lambda item: (context.rfind(item) + len(item), len(item)),
                )
                if labels_in_context
                else None
            )
            if label is None:
                continue
            metrics.append(
                {
                    "value": f"{match.group(1)}{match.group(2)}",
                    "label": label,
                    "detail": "根据公开资料",
                }
            )

        return metrics

    def _collect_evidence_points(
        self,
        source_packets: list[dict],
        *,
        topic: str = "",
    ) -> list[str]:
        points = []
        for packet in source_packets:
            for result in packet.get("results") or []:
                snippet = self._sanitize_source_snippet(
                    " ".join(
                        str(result.get(key) or "") for key in ("title", "snippet", "raw_content")
                    )
                )
                if (
                    snippet
                    and not self._is_low_signal_source_sentence(snippet)
                    and not self._contains_scraped_noise(snippet)
                    and self._is_topic_relevant_evidence(snippet, topic)
                ):
                    points.append(snippet[:180])
        return points[:12]

    @staticmethod
    def _contains_scraped_noise(text: str) -> bool:
        return bool(
            _SCRAPED_NOISE_PATTERN.search(text or "")
            or re.search(
                r"%u[0-9a-f]{4}|#u[0-9a-f]{4}|page\s+\d+\s*-\s*demo|"
                r"automated malware analysis|joe sandbox",
                text or "",
                flags=re.IGNORECASE,
            )
        )

    @staticmethod
    def _is_topic_relevant_evidence(text: str, topic: str) -> bool:
        """Reject cross-topic search hits when the subject has a stable Latin name."""
        if ConversationAgent._is_a_share_market_topic(topic):
            return ConversationAgent._is_a_share_market_evidence(text)
        subject_tokens = re.findall(r"[a-zA-Z][a-zA-Z0-9_-]{2,}", topic or "")
        if not subject_tokens:
            return True
        lowered = (text or "").lower()
        return any(token.lower() in lowered for token in subject_tokens)

    def _validate_ppt_plan(
        self,
        *,
        topic: str,
        user_input: str,
        slides: list[dict],
        source_packets: list[dict],
    ) -> list[str]:
        issues: list[str] = []
        evidence_count = len(self._collect_evidence_points(source_packets, topic=topic))
        qualitative_deck_confirmed = self._is_qualitative_deck_confirmed(user_input)
        minimum_evidence = 1 if qualitative_deck_confirmed else 3
        if evidence_count < minimum_evidence:
            issues.append(f"可用资料少于 {minimum_evidence} 条")
        if len(slides) < 5:
            issues.append("内容页少于 5 页")
        for index, slide in enumerate(slides, start=1):
            body = str(slide.get("body") or "").strip()
            layout = str(slide.get("layout") or "").strip().lower()
            metrics = slide.get("metrics")
            if len(body) < 60:
                issues.append(f"第 {index} 页：正文少于 60 字符")
            if layout == "kpi" and not self._has_supported_kpi_metrics(metrics):
                issues.append(f"第 {index} 页：KPI 版式缺少至少两项可核验指标")
            for issue in validate_slide_content(slide):
                # Source-backed research slides may describe a metric's scope or
                # statistical method without repeating a narrow set of keywords.
                # Evidence availability is checked at deck level; do not turn this
                # lexical heuristic into a false user-facing ambiguity.
                if (evidence_count >= 3 or qualitative_deck_confirmed) and issue.startswith(
                    "有效信息不足"
                ):
                    continue
                issues.append(f"第 {index} 页：{issue}")
            rendered_text = " ".join(
                str(slide.get(field) or "") for field in ("title", "body", "key_message")
            )
            if any(marker in rendered_text for marker in ("市场分析 ##", "财经头条", "新浪财经")):
                issues.append(f"第 {index} 页：包含网页抓取噪声")
            if "资料不足" in rendered_text:
                issues.append(f"第 {index} 页：不应把资料缺口当作交付内容")
            for previous_index, previous in enumerate(slides[: index - 1], start=1):
                previous_text = " ".join(
                    str(previous.get(field) or "") for field in ("body", "key_message")
                )
                current_text = " ".join(
                    str(slide.get(field) or "") for field in ("body", "key_message")
                )
                current_normalized = re.sub(r"[^\w\u4e00-\u9fff]+", "", current_text)
                previous_normalized = re.sub(r"[^\w\u4e00-\u9fff]+", "", previous_text)
                if current_normalized and current_normalized == previous_normalized:
                    issues.append(f"第 {index} 页：与第 {previous_index} 页内容重复")
                    break
        if self._is_tutorial_request(topic, user_input) and any(
            "行业影响" in str(slide) or "挑战与机遇" in str(slide) for slide in slides
        ):
            issues.append("技术教程不应使用行业影响报告结构")
        return issues

    @staticmethod
    def _is_qualitative_deck_confirmed(user_input: str) -> bool:
        """Recognize the explicit quality-gate choice for a non-quantitative deck."""
        normalized = re.sub(r"\s+", "", user_input or "")
        return "确认先制作不依赖量化数据的说明版" in normalized

    def _validate_docx_plan(
        self,
        *,
        topic: str,
        structure: dict,
        source_packets: list[dict],
    ) -> list[str]:
        """Reject a Word plan when it cannot support a factual report safely."""
        issues: list[str] = []
        evidence = self._collect_evidence_points(source_packets, topic=topic)
        if len(evidence) < 3:
            issues.append("可用资料少于 3 条")
        sections = list(structure.get("sections") or [])
        if len(sections) < 4:
            issues.append("章节数量少于 4 节")
        if re.match(r"^是[“\"']", topic):
            issues.append("主题包含未清理的连接词")
        total_body_length = 0
        for section in sections:
            body = str(section.get("body") or "")
            total_body_length += len(body.strip())
            if not body:
                issues.append(f"“{section.get('title') or '未命名章节'}”缺少正文")
            elif len(body.strip()) < 120:
                issues.append(f"“{section.get('title') or '未命名章节'}”正文少于 120 字符")
            elif self._contains_scraped_noise(body) or self._is_low_signal_source_sentence(body):
                issues.append(f"“{section.get('title') or '未命名章节'}”包含无效网页内容")
        if total_body_length < 700:
            issues.append("报告总正文少于 700 字符")
        return issues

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
                        section.get("title") or section.get("heading") or f"第 {index + 1} 页"
                    ),
                    "body": body,
                }
            )
            if str(
                normalized[-1].get("layout") or ""
            ).lower() == "kpi" and not self._has_supported_kpi_metrics(
                normalized[-1].get("metrics")
            ):
                normalized[-1]["layout"] = "three_forces"
        return normalized

    def _ensure_requested_ppt_length(
        self,
        topic: str,
        slides: list[dict],
        user_input: str,
        source_packets: list[dict],
    ) -> list[dict]:
        """Honor an explicit total-page request without inventing unsupported facts.

        The presentation tool adds one cover page, so a request for 12 pages
        requires 11 content slides. Extra slides reuse only retrieved evidence and
        make their analytical angle explicit.
        """
        match = re.search(r"(?<!第)(\d{1,2})\s*页", user_input or "")
        if not match:
            return slides
        total_pages = int(match.group(1))
        target_content_pages = min(14, max(3, total_pages - 1))
        if len(slides) >= target_content_pages:
            return slides
        evidence = self._collect_evidence_points(source_packets, topic=topic)
        if not evidence:
            return slides
        angles = [
            "研究范围与数据口径",
            "指数与估值表现",
            "宏观环境与政策变量",
            "流动性与资金面",
            "行业结构与主线",
            "重点公司与市场结构",
            "投资者行为与风险偏好",
            "情景对比与关键变量",
            "风险提示与监测指标",
            "投资策略与结论",
        ]
        layouts = ["statement", "three_forces", "timeline", "matrix", "comparison", "section"]
        expanded = list(slides)
        while len(expanded) < target_content_pages:
            index = len(expanded)
            expanded.append(
                {
                    "title": angles[index % len(angles)],
                    "body": evidence[index % len(evidence)],
                    "layout": layouts[index % len(layouts)],
                    "key_message": "本页仅整理已检索到的公开资料，并保留数据口径与适用边界。",
                }
            )
        return expanded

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
        if any(
            marker in lowered
            for marker in (
                "skip to content",
                "登录",
                "版权",
                "安装chrome",
                "人浏览",
                "目前我已经",
                "扫一扫",
                "最希望",
                "整合哪些工具",
            )
        ):
            return True
        navigation_markers = (
            "移动版",
            "网页版",
            "首页",
            "快讯",
            "要闻",
            "数据资讯",
            "盯盘面",
            "看资金",
            "沪市主板",
            "深市主板",
            "科创板",
        )
        return sum(marker in text for marker in navigation_markers) >= 3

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
