"""
Feishu Bot Service

通过飞书长连接模式接收消息，复用现有 ConversationAgent 处理文本请求。
"""

import asyncio
import json
import queue
import re
import threading
import time
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import lark_oapi as lark
import lark_oapi.ws.client as lark_ws_client
from lark_oapi.api.im.v1 import (
    P2ImMessageReceiveV1,
    ReplyMessageRequest,
    ReplyMessageRequestBody,
)

from apps.api.app.services.feishu_session_store import get_feishu_session_store
from apps.api.app.services.session_store import get_session_store
from config import settings
from packages.agent_core.conversation import ConversationAgent
from packages.schemas.conversation import Session

MENTION_TAG_RE = re.compile(r"<at\b[^>]*>.*?</at>", re.IGNORECASE | re.DOTALL)
MENTION_KEY_RE = re.compile(r"@_user_\d+")


@dataclass
class FeishuInboundMessage:
    event_id: str
    message_id: str
    chat_id: str
    chat_type: str
    open_id: str
    text: str
    mentioned: bool


class FeishuBotService:
    """飞书机器人服务。"""

    def __init__(self) -> None:
        self._enabled = settings.feishu_enabled
        self._configured = bool(settings.feishu_app_id and settings.feishu_app_secret)
        self._started = False
        self._lock = threading.Lock()
        self._queue: queue.Queue[FeishuInboundMessage] = queue.Queue()
        self._stop_event = threading.Event()
        self._worker_thread: threading.Thread | None = None
        self._listener_thread: threading.Thread | None = None
        self._recent_event_ids: dict[str, float] = {}
        self._recent_lock = threading.Lock()
        self._session_store = get_session_store()
        self._feishu_session_store = get_feishu_session_store()
        self._agent = ConversationAgent()
        self._client = lark.Client.builder() \
            .app_id(settings.feishu_app_id) \
            .app_secret(settings.feishu_app_secret) \
            .log_level(self._parse_log_level(settings.feishu_log_level)) \
            .build()
        self._ws_client: lark.ws.Client | None = None

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def configured(self) -> bool:
        return self._configured

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self._enabled,
            "configured": self._configured,
            "started": self._started,
            "listener_alive": bool(self._listener_thread and self._listener_thread.is_alive()),
            "worker_alive": bool(self._worker_thread and self._worker_thread.is_alive()),
            "queued_messages": self._queue.qsize(),
            "mapped_sessions": self._feishu_session_store.size(),
        }

    def start(self) -> None:
        if not self._enabled or not self._configured:
            return

        with self._lock:
            if self._started:
                return

            log_level = self._parse_log_level(settings.feishu_log_level)
            handler = (
                lark.EventDispatcherHandler.builder("", "", log_level)
                .register_p2_im_message_receive_v1(self._on_message_receive)
                .build()
            )
            self._ws_client = lark.ws.Client(
                settings.feishu_app_id,
                settings.feishu_app_secret,
                log_level=log_level,
                event_handler=handler,
            )
            self._worker_thread = threading.Thread(
                target=self._worker_loop,
                name="feishu-bot-worker",
                daemon=True,
            )
            self._listener_thread = threading.Thread(
                target=self._listener_loop,
                name="feishu-bot-listener",
                daemon=True,
            )
            self._worker_thread.start()
            self._listener_thread.start()
            self._started = True

    def shutdown(self) -> None:
        self._stop_event.set()

    def _listener_loop(self) -> None:
        assert self._ws_client is not None
        try:
            thread_loop = asyncio.new_event_loop()
            asyncio.set_event_loop(thread_loop)
            lark_ws_client.loop = thread_loop
            self._ws_client.start()
        except Exception as exc:
            print(f"[feishu] listener stopped: {exc}")

    def _worker_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                inbound = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue

            try:
                self._process_message(inbound)
            except Exception as exc:
                self._safe_reply(
                    inbound.message_id,
                    f"处理消息时出错了：{exc}",
                )
            finally:
                self._queue.task_done()

    def _on_message_receive(self, data: P2ImMessageReceiveV1) -> None:
        inbound = self._build_inbound_message(data)
        if inbound is None:
            return
        if self._is_duplicate(inbound.event_id):
            return
        self._queue.put(inbound)

    def _build_inbound_message(
        self,
        data: P2ImMessageReceiveV1,
    ) -> FeishuInboundMessage | None:
        event = data.event
        header = data.header
        if event is None or header is None or event.message is None:
            return None

        message = event.message
        sender = event.sender
        sender_id = sender.sender_id if sender else None
        open_id = sender_id.open_id if sender_id else ""
        sender_type = sender.sender_type if sender else ""

        if sender_type and sender_type != "user":
            return None

        message_type = message.message_type or ""
        text = self._extract_text(message.content or "")
        mentioned = bool(message.mentions)

        if message.chat_type == "group" and not mentioned:
            return None

        if message_type != "text":
            text = "__UNSUPPORTED_MESSAGE__"

        if not text:
            return None

        return FeishuInboundMessage(
            event_id=header.event_id or message.message_id or uuid4().hex,
            message_id=message.message_id or "",
            chat_id=message.chat_id or "",
            chat_type=message.chat_type or "unknown",
            open_id=open_id,
            text=text,
            mentioned=mentioned,
        )

    def _process_message(self, inbound: FeishuInboundMessage) -> None:
        if inbound.text == "__UNSUPPORTED_MESSAGE__":
            self._safe_reply(
                inbound.message_id,
                (
                    "当前飞书入口先支持文本消息。"
                    "文件、图片和语音后续再接；现在可以先发文本需求，"
                    "或者改走 Web 端上传文件。"
                ),
            )
            return

        session = self._get_or_create_session(inbound)
        try:
            reply = self._agent.chat(session, inbound.text)
            self._session_store.update(session.id)
        except Exception as exc:
            self._session_store.update(session.id)
            reply = f"消息已收到，但处理失败：{exc}"

        self._safe_reply(inbound.message_id, reply)

    def _get_or_create_session(self, inbound: FeishuInboundMessage) -> Session:
        conversation_key = self._build_conversation_key(inbound)
        session_id = self._feishu_session_store.get(conversation_key)
        session = self._session_store.get(session_id) if session_id else None
        if session is not None:
            return session

        chat_label = "私聊" if inbound.chat_type == "p2p" else "群聊"
        suffix = inbound.open_id[-6:] if inbound.open_id else inbound.chat_id[-6:]
        session = Session(
            title=f"飞书{chat_label}-{suffix}",
            model=settings.llm_model,
        )
        self._session_store.create(session)
        self._feishu_session_store.set(conversation_key, session.id)
        return session

    def _build_conversation_key(self, inbound: FeishuInboundMessage) -> str:
        return f"{inbound.chat_type}:{inbound.chat_id}"

    def _safe_reply(self, message_id: str, text: str) -> None:
        if not message_id:
            return

        body = (
            ReplyMessageRequestBody.builder()
            .msg_type("text")
            .content(json.dumps({"text": text}, ensure_ascii=False))
            .reply_in_thread(settings.feishu_reply_in_thread)
            .uuid(uuid4().hex)
            .build()
        )
        request = (
            ReplyMessageRequest.builder()
            .message_id(message_id)
            .request_body(body)
            .build()
        )
        response = self._client.im.v1.message.reply(request)
        if not lark.BaseResponse.success(response):
            code = getattr(response, "code", "unknown")
            msg = getattr(response, "msg", "unknown")
            print(f"[feishu] reply failed: code={code} msg={msg}")

    def _extract_text(self, content: str) -> str:
        try:
            payload = json.loads(content)
        except json.JSONDecodeError:
            return content.strip()

        text = payload.get("text", "")
        text = MENTION_TAG_RE.sub("", text)
        text = MENTION_KEY_RE.sub("", text)
        return " ".join(text.split()).strip()

    def _is_duplicate(self, event_id: str) -> bool:
        now = time.time()
        with self._recent_lock:
            expired = [
                key
                for key, ts in self._recent_event_ids.items()
                if now - ts > 600
            ]
            for key in expired:
                self._recent_event_ids.pop(key, None)

            if event_id in self._recent_event_ids:
                return True

            self._recent_event_ids[event_id] = now
            return False

    @staticmethod
    def _parse_log_level(level: str) -> lark.LogLevel:
        normalized = (level or "INFO").upper()
        return {
            "DEBUG": lark.LogLevel.DEBUG,
            "INFO": lark.LogLevel.INFO,
            "WARNING": lark.LogLevel.WARNING,
            "ERROR": lark.LogLevel.ERROR,
            "CRITICAL": lark.LogLevel.CRITICAL,
        }.get(normalized, lark.LogLevel.INFO)


_service: FeishuBotService | None = None


def get_feishu_bot_service() -> FeishuBotService:
    global _service
    if _service is None:
        _service = FeishuBotService()
    return _service
