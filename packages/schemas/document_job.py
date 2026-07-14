"""Canonical lifecycle model for generated document artifacts.

The model is intentionally independent from chat, OfficeCLI, and any individual
output format. Those layers adapt a :class:`DocumentJob` rather than storing
their own incompatible pending-task payloads.
"""

from datetime import datetime
from enum import StrEnum
from uuid import uuid4

from pydantic import BaseModel, Field


class DocumentFormat(StrEnum):
    DOCX = "docx"
    PPTX = "pptx"
    PDF = "pdf"
    XLSX = "xlsx"


class DocumentJobStatus(StrEnum):
    PLANNED = "planned"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    GENERATING = "generating"
    VALIDATING = "validating"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


_ALLOWED_TRANSITIONS: dict[DocumentJobStatus, set[DocumentJobStatus]] = {
    DocumentJobStatus.PLANNED: {
        DocumentJobStatus.AWAITING_CONFIRMATION,
        DocumentJobStatus.CANCELLED,
        DocumentJobStatus.FAILED,
    },
    DocumentJobStatus.AWAITING_CONFIRMATION: {
        DocumentJobStatus.GENERATING,
        DocumentJobStatus.CANCELLED,
    },
    DocumentJobStatus.GENERATING: {
        DocumentJobStatus.VALIDATING,
        DocumentJobStatus.COMPLETED,
        DocumentJobStatus.FAILED,
    },
    DocumentJobStatus.VALIDATING: {
        DocumentJobStatus.COMPLETED,
        DocumentJobStatus.FAILED,
    },
    DocumentJobStatus.COMPLETED: set(),
    DocumentJobStatus.FAILED: set(),
    DocumentJobStatus.CANCELLED: set(),
}


class DocumentPlan(BaseModel):
    """Format-neutral plan plus the renderer payload chosen by the planner."""

    summary: str = ""
    compose_tool: str
    compose_payload: dict = Field(default_factory=dict)
    evidence_summary: dict = Field(default_factory=dict)


class DocumentArtifact(BaseModel):
    """A file produced by a document job."""

    title: str
    file_path: str
    output_format: DocumentFormat
    content_id: str | None = None


class DocumentJob(BaseModel):
    """The sole source of truth for one planned document write."""

    job_id: str = Field(default_factory=lambda: f"document_{uuid4().hex}")
    session_id: str | None = None
    user_input: str = ""
    topic: str
    output_format: DocumentFormat
    focus: str = "overview"
    status: DocumentJobStatus = DocumentJobStatus.PLANNED
    plan: DocumentPlan
    artifacts: list[DocumentArtifact] = Field(default_factory=list)
    error: str | None = None
    created_at: datetime = Field(default_factory=datetime.now)
    updated_at: datetime = Field(default_factory=datetime.now)

    def transition(self, status: DocumentJobStatus, *, error: str | None = None) -> None:
        """Advance the job through its explicit lifecycle."""
        if status == self.status:
            return
        if status not in _ALLOWED_TRANSITIONS[self.status]:
            raise ValueError(f"Invalid document job transition: {self.status} -> {status}")
        self.status = status
        self.error = error
        self.updated_at = datetime.now()

    def add_artifact(self, artifact: DocumentArtifact) -> None:
        if self.status not in {DocumentJobStatus.GENERATING, DocumentJobStatus.VALIDATING}:
            raise ValueError("Artifacts may only be added while a document job is running")
        self.artifacts.append(artifact)
        self.updated_at = datetime.now()

