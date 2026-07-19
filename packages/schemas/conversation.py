"""
对话数据模型

定义对话型 agent 的会话和消息结构。
- Session: 一个对话会话（含历史消息、状态）
- Message: 单条消息（user/assistant/tool）
"""

from datetime import datetime
from enum import StrEnum
from uuid import uuid4

from pydantic import BaseModel, Field


class SessionStatus(StrEnum):
    """会话状态"""

    IDLE = "idle"
    THINKING = "thinking"
    CALLING_TOOL = "calling_tool"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    SAVING = "saving"
    ERROR = "error"


class ToolCallInfo(BaseModel):
    """LLM 发起的工具调用记录（用于展示）"""

    id: str = ""
    name: str
    arguments: dict


class ResearchReference(BaseModel):
    """单条研究参考来源"""

    title: str = ""
    url: str = ""
    note: str = ""


class ResearchArtifact(BaseModel):
    """结构化研究结果，可在后续文档任务中复用"""

    topic: str
    user_goal: str = ""
    summary: str = ""
    key_points: list[str] = Field(default_factory=list)
    queries: list[str] = Field(default_factory=list)
    references: list[ResearchReference] = Field(default_factory=list)
    source_packets: list[dict] = Field(default_factory=list)


class Message(BaseModel):
    """单条对话消息

    兼容 OpenAI message 格式，同时额外存储用于展示的字段。
    """

    role: str
    content: str = ""
    reasoning_content: str | None = None
    tool_calls: list[ToolCallInfo] = Field(default_factory=list)
    tool_name: str | None = None
    tool_call_id: str | None = None
    created_at: datetime = Field(default_factory=datetime.now)
    metadata: dict = Field(default_factory=dict)  # 存储文件信息等额外数据


class ToolInfo(BaseModel):
    """工具元信息（用于展示给前端）"""

    name: str
    description: str


class Session(BaseModel):
    """对话会话"""

    id: str = Field(default_factory=lambda: uuid4().hex[:12])
    title: str = "新会话"
    status: SessionStatus = SessionStatus.IDLE
    model: str = ""
    messages: list[Message] = Field(default_factory=list)
    tools: list[ToolInfo] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=datetime.now)
    updated_at: datetime = Field(default_factory=datetime.now)
    context_summary: str = ""
    context_summary_up_to: int = 0
    # Persisted per-session SSE cursor used for reconnect de-duplication.
    sse_sequence: int = 0
    # 当前会话中用户正在处理的内容对象。它是后续“这份/整理成 Word”等
    # 指代的唯一持久化锚点，而不是从最近一条消息猜测出来的临时状态。
    active_content_id: str | None = None
    active_content_title: str = ""

    def touch(self) -> None:
        """更新时间戳"""
        self.updated_at = datetime.now()
