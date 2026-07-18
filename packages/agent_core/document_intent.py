"""Hybrid rule + LLM document-intent resolver.

The module is intentionally the single seam between free-form requests and the
controlled document workflow.  Callers receive a validated ``DocumentIntent``;
they do not need to know the capability prompt, JSON parsing, or fallbacks.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from packages.schemas.document_intent import (
    DocumentIntent,
    DocumentRequestKind,
    ResearchStrategy,
    VisualRequirement,
)
from packages.schemas.document_job import DocumentFormat

_TUTORIAL_MARKERS = ("快速入门", "入门", "教程", "教学", "学习", "实操", "基础")
_TECHNICAL_EXPLANATION_MARKERS = (
    "缺陷类型",
    "检测方法",
    "技术原理",
    "工作原理",
    "方法分类",
    "技术路线",
)
_RESEARCH_MARKERS = ("调研", "研究", "白皮书", "趋势", "市场", "行业")
_PLAN_MARKERS = ("方案", "计划", "路线图", "实施")
_COMPARISON_MARKERS = ("对比", "选型", "比较", "优缺点")
_VISUAL_MARKERS = ("图文并茂", "配图", "图片", "示意图", "架构图", "流程图")

DOCUMENT_INTENT_CAPABILITIES: dict[str, Any] = {
    "supported_outputs": ["docx", "pptx", "pdf", "xlsx"],
    "ppt_capabilities": {
        "layouts": ["cover", "process", "timeline", "matrix", "kpi", "comparison"],
        "native_diagrams": True,
        "external_image_assets": False,
        "charts": True,
    },
    "research_capabilities": {
        "web_search": True,
        "official_sources_preferred": True,
        "citations_default": False,
    },
    "delivery_constraints": {
        "file_write_requires_confirmation": True,
        "unsupported_evidence_must_not_be_invented": True,
        "visual_requirements_must_be_verified": True,
    },
}


class HybridDocumentIntentResolver:
    """Return one constrained intent from rules and an optional LLM adapter."""

    def __init__(self, llm_call: Callable[[str], str | None] | None = None):
        self._llm_call = llm_call

    def resolve(
        self,
        *,
        user_input: str,
        output_format: DocumentFormat,
        topic: str,
        focus: str,
    ) -> DocumentIntent:
        baseline = self._rule_intent(
            user_input=user_input,
            output_format=output_format,
            topic=topic,
            focus=focus,
        )
        candidate = self._llm_intent(user_input, output_format, topic, focus)
        return self._merge(baseline, candidate)

    @staticmethod
    def _rule_intent(
        *,
        user_input: str,
        output_format: DocumentFormat,
        topic: str,
        focus: str,
    ) -> DocumentIntent:
        text = f"{topic} {user_input}".lower()
        if any(marker in text for marker in (*_TUTORIAL_MARKERS, *_TECHNICAL_EXPLANATION_MARKERS)):
            request_kind = DocumentRequestKind.TECHNICAL_TUTORIAL
            research_strategy = ResearchStrategy.OFFICIAL_TECHNICAL_DOCS
        elif any(marker in text for marker in _COMPARISON_MARKERS):
            request_kind = DocumentRequestKind.DECISION_COMPARISON
            research_strategy = ResearchStrategy.AUTHORITATIVE_REPORTS
        elif any(marker in text for marker in _PLAN_MARKERS):
            request_kind = DocumentRequestKind.PROJECT_PLAN
            research_strategy = ResearchStrategy.USER_CONTEXT
        elif focus == "research" or any(marker in text for marker in _RESEARCH_MARKERS):
            request_kind = DocumentRequestKind.RESEARCH_REPORT
            research_strategy = ResearchStrategy.AUTHORITATIVE_REPORTS
        else:
            request_kind = DocumentRequestKind.BUSINESS_REPORT
            research_strategy = ResearchStrategy.GENERAL_WEB

        wants_visuals = output_format is DocumentFormat.PPTX and any(
            marker in text for marker in _VISUAL_MARKERS
        )
        return DocumentIntent(
            output_format=output_format,
            topic=topic,
            request_kind=request_kind,
            research_strategy=research_strategy,
            visual_requirement=(
                VisualRequirement.NATIVE_DIAGRAMS if wants_visuals else VisualRequirement.NONE
            ),
            needs_external_images=False,
            confidence=0.7,
            classification_source="rules",
        )

    def _llm_intent(
        self,
        user_input: str,
        output_format: DocumentFormat,
        topic: str,
        focus: str,
    ) -> DocumentIntent | None:
        if self._llm_call is None:
            return None
        prompt = (
            "你是文档任务意图分类器。仅返回 JSON，不要解释。\n"
            f"系统能力目录：{json.dumps(DOCUMENT_INTENT_CAPABILITIES, ensure_ascii=False)}\n"
            "输出字段：topic, request_kind, audience, research_strategy, "
            "visual_requirement, needs_external_images, missing_information, confidence。\n"
            "request_kind 仅可为 technical_tutorial/research_report/business_report/"
            "project_plan/decision_comparison/general。\n"
            "research_strategy 仅可为 official_technical_docs/authoritative_reports/"
            "user_context/general_web。\n"
            "visual_requirement 仅可为 none/native_diagrams/external_images。\n"
            "不得承诺能力目录中不存在的 external_image_assets；不确定时填 missing_information。\n"
            f"已由运行时确定的格式：{output_format.value}；主题候选：{topic}；焦点：{focus}。\n"
            f"用户请求：{user_input}"
        )
        try:
            raw = self._llm_call(prompt)
            if not raw:
                return None
            data = json.loads(_strip_json_fence(raw))
            return DocumentIntent(output_format=output_format, **data)
        except (TypeError, ValueError, json.JSONDecodeError):
            return None

    @staticmethod
    def _merge(baseline: DocumentIntent, candidate: DocumentIntent | None) -> DocumentIntent:
        if candidate is None:
            return baseline
        merged = baseline.model_copy(
            update={
                "audience": candidate.audience or baseline.audience,
                "missing_information": candidate.missing_information,
                "confidence": max(baseline.confidence, candidate.confidence),
                "classification_source": "hybrid",
            }
        )
        if baseline.request_kind is DocumentRequestKind.BUSINESS_REPORT:
            merged.request_kind = candidate.request_kind
            merged.research_strategy = candidate.research_strategy
        if candidate.visual_requirement is VisualRequirement.NATIVE_DIAGRAMS:
            merged.visual_requirement = candidate.visual_requirement
        # The runtime, not the model, decides whether an unsupported capability exists.
        merged.needs_external_images = False
        if candidate.needs_external_images:
            merged.missing_information = [
                *merged.missing_information,
                "当前运行时未接入外部图片素材能力，将改用原生图示或请用户提供图片。",
            ]
        return merged


def _strip_json_fence(value: str) -> str:
    return re.sub(r"^```(?:json)?\s*|\s*```$", "", value.strip(), flags=re.IGNORECASE)
