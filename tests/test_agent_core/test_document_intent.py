import json
import random

from packages.agent_core.document_intent import HybridDocumentIntentResolver
from packages.agent_core.office_request_resolver import OfficeRequestResolver
from packages.schemas.document_intent import (
    DocumentRequestKind,
    ResearchStrategy,
    VisualRequirement,
)
from packages.schemas.document_job import DocumentFormat


class _Owner:
    _DIRECT_DOCUMENT_KINDS = ("ppt", "docx")

    @staticmethod
    def _clean_research_topic(value: str) -> str:
        return value.strip()

    @staticmethod
    def _is_research_request(value: str) -> bool:
        return bool(any(marker in value for marker in ("调研", "研究", "趋势", "市场")))

    def _infer_office_focus(self, value: str) -> str:
        return "research" if self._is_research_request(value) else "overview"

    @staticmethod
    def _build_office_clarification_message(*_args, **_kwargs) -> str:
        return ""


def test_llm_intent_is_constrained_by_runtime_capabilities():
    prompts = []

    def fake_llm(prompt: str) -> str:
        prompts.append(prompt)
        return json.dumps(
            {
                "topic": "HALCON 快速入门",
                "request_kind": "research_report",
                "audience": "机器视觉初学者",
                "research_strategy": "general_web",
                "visual_requirement": "external_images",
                "needs_external_images": True,
                "missing_information": [],
                "confidence": 0.91,
            }
        )

    resolver = HybridDocumentIntentResolver(fake_llm)
    intent = resolver.resolve(
        user_input="做一份 HALCON 快速入门 PPT，要求图文并茂",
        output_format=DocumentFormat.PPTX,
        topic="HALCON 快速入门",
        focus="overview",
    )

    assert "系统能力目录" in prompts[0]
    assert intent.output_format is DocumentFormat.PPTX
    assert intent.request_kind is DocumentRequestKind.TECHNICAL_TUTORIAL
    assert intent.research_strategy is ResearchStrategy.OFFICIAL_TECHNICAL_DOCS
    assert intent.visual_requirement is VisualRequirement.NATIVE_DIAGRAMS
    assert intent.needs_external_images is False
    assert intent.classification_source == "hybrid"
    assert any("未接入外部图片素材能力" in item for item in intent.missing_information)


def test_invalid_llm_response_falls_back_to_deterministic_rules():
    resolver = HybridDocumentIntentResolver(lambda _prompt: "not-json")

    intent = resolver.resolve(
        user_input="写一份工业视觉检测市场趋势 Word 报告",
        output_format=DocumentFormat.DOCX,
        topic="工业视觉检测市场趋势",
        focus="research",
    )

    assert intent.request_kind is DocumentRequestKind.RESEARCH_REPORT
    assert intent.research_strategy is ResearchStrategy.AUTHORITATIVE_REPORTS
    assert intent.classification_source == "rules"


def test_technical_explanation_topic_uses_technical_sources_not_market_report_queries():
    resolver = HybridDocumentIntentResolver()

    intent = resolver.resolve(
        user_input="帮我做一份报告 这个报告是“工业检测缺陷类型以及检测方法”",
        output_format=DocumentFormat.DOCX,
        topic="工业检测缺陷类型以及检测方法",
        focus="overview",
    )

    assert intent.request_kind is DocumentRequestKind.TECHNICAL_TUTORIAL
    assert intent.research_strategy is ResearchStrategy.OFFICIAL_TECHNICAL_DOCS


def test_seeded_five_word_and_ppt_requests_do_not_deviate_from_expected_routes():
    cases = [
        ("帮我做一份 HALCON 快速入门 PPT，面向新人", "ppt", "technical_tutorial"),
        ("帮我写一份工业视觉检测市场趋势 Word 报告", "docx", "research_report"),
        ("生成一份本周项目进展 Word 工作总结", "docx", "business_report"),
        ("制作 YOLO 缺陷检测实施方案 PPT", "ppt", "project_plan"),
        ("做一份工业相机选型对比 PPT", "ppt", "decision_comparison"),
    ]
    resolver = OfficeRequestResolver(_Owner())

    for user_input, expected_format, expected_kind in random.Random(20260716).sample(cases, k=5):
        result = resolver.analyze_office_request(
            user_input,
            "ppt" if expected_format == "ppt" else "docx",
        )

        assert result is not None
        intent = result["document_intent"]
        assert intent["output_format"] == (
            "pptx" if expected_format == "ppt" else "docx"
        )
        assert intent["request_kind"] == expected_kind
