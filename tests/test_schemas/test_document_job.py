import pytest

from packages.schemas.document_job import (
    DocumentArtifact,
    DocumentFormat,
    DocumentJob,
    DocumentJobStatus,
    DocumentPlan,
)


def test_document_job_tracks_a_confirmed_document_write_to_completion():
    job = DocumentJob(
        topic="AI 行业影响",
        output_format=DocumentFormat.PPTX,
        plan=DocumentPlan(
            compose_tool="create_presentation_from_outline",
            compose_payload={"title": "AI 行业影响"},
        ),
    )

    job.transition(DocumentJobStatus.AWAITING_CONFIRMATION)
    job.transition(DocumentJobStatus.GENERATING)
    job.add_artifact(
        DocumentArtifact(
            title="AI 行业影响",
            file_path="/tmp/ai-impact.pptx",
            output_format=DocumentFormat.PPTX,
        )
    )
    job.transition(DocumentJobStatus.VALIDATING)
    job.transition(DocumentJobStatus.COMPLETED)

    assert job.status is DocumentJobStatus.COMPLETED
    assert job.artifacts[0].output_format is DocumentFormat.PPTX


def test_document_job_rejects_writes_before_confirmation():
    job = DocumentJob(
        topic="市场报告",
        output_format=DocumentFormat.DOCX,
        plan=DocumentPlan(compose_tool="render_document_template"),
    )

    with pytest.raises(ValueError, match="Invalid document job transition"):
        job.transition(DocumentJobStatus.GENERATING)

