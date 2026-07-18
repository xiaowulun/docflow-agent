"""Structured, capability-constrained understanding of a document request."""

from enum import StrEnum

from pydantic import BaseModel, Field

from packages.schemas.document_job import DocumentFormat


class DocumentRequestKind(StrEnum):
    TECHNICAL_TUTORIAL = "technical_tutorial"
    RESEARCH_REPORT = "research_report"
    BUSINESS_REPORT = "business_report"
    PROJECT_PLAN = "project_plan"
    DECISION_COMPARISON = "decision_comparison"
    GENERAL = "general"


class ResearchStrategy(StrEnum):
    OFFICIAL_TECHNICAL_DOCS = "official_technical_docs"
    AUTHORITATIVE_REPORTS = "authoritative_reports"
    USER_CONTEXT = "user_context"
    GENERAL_WEB = "general_web"


class VisualRequirement(StrEnum):
    NONE = "none"
    NATIVE_DIAGRAMS = "native_diagrams"
    EXTERNAL_IMAGES = "external_images"


class DocumentIntent(BaseModel):
    """The sole intent contract shared by routing, research, and planning."""

    output_format: DocumentFormat
    topic: str
    request_kind: DocumentRequestKind = DocumentRequestKind.GENERAL
    audience: str = "通用读者"
    research_strategy: ResearchStrategy = ResearchStrategy.GENERAL_WEB
    visual_requirement: VisualRequirement = VisualRequirement.NONE
    needs_external_images: bool = False
    missing_information: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.5, ge=0, le=1)
    classification_source: str = "rules"
