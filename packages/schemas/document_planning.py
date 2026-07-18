"""Constrained semantic planning contracts shared by document formats."""

from pydantic import BaseModel, Field


class ResearchQueryPlan(BaseModel):
    """One evidence-seeking query, never a generated factual claim."""

    angle: str = Field(min_length=2, max_length=30)
    query: str = Field(min_length=4, max_length=160)


class DocumentSectionPlan(BaseModel):
    """A section title paired with the evidence it must earn before rendering."""

    title: str = Field(min_length=2, max_length=40)
    evidence_requirement: str = Field(min_length=1, max_length=80)


class SemanticDocumentPlan(BaseModel):
    """Validated plan used for retrieval and evidence-grounded composition."""

    topic: str
    queries: list[ResearchQueryPlan] = Field(min_length=3, max_length=5)
    sections: list[DocumentSectionPlan] = Field(min_length=3, max_length=8)
    planning_source: str = "fallback"
