"""Stable two-layer Server-Sent Event contract for chat and document tasks."""

from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator

from packages.schemas.task import TaskStatus


class SSEEventType(StrEnum):
    """Events emitted by the chat stream."""

    TEXT = "text"
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    TASK_EVENT = "task_event"
    DONE = "done"
    ERROR = "error"


class TaskEventPayload(BaseModel):
    """Task-only payload nested inside a :class:`SSEEvent` envelope."""

    task_id: str
    status: TaskStatus
    plan_version: int = Field(ge=1)
    execution_path: str
    artifact_kind: str
    steps: list[dict[str, Any]] = Field(default_factory=list)
    confirmation_request: dict[str, Any] | None = None
    result: dict[str, Any] | None = None


class SSEEvent(BaseModel):
    """Wire event with a task-free base envelope and typed task payloads."""

    type: SSEEventType
    event_id: str = Field(default_factory=lambda: uuid4().hex)
    sequence: int = Field(ge=1)
    payload: dict[str, Any]

    @model_validator(mode="after")
    def validate_payload(self) -> "SSEEvent":
        if self.type is SSEEventType.TASK_EVENT:
            self.payload = TaskEventPayload.model_validate(self.payload).model_dump(mode="json")
        elif self.type is SSEEventType.ERROR:
            if not self.payload.get("error") or not self.payload.get("error_detail"):
                raise ValueError("error events require error and error_detail")
        return self

    @classmethod
    def create(
        cls,
        *,
        sequence: int,
        event_type: SSEEventType,
        payload: dict[str, Any] | TaskEventPayload,
    ) -> "SSEEvent":
        serialized_payload = (
            payload.model_dump(mode="json") if isinstance(payload, TaskEventPayload) else payload
        )
        return cls(type=event_type, sequence=sequence, payload=serialized_payload)
