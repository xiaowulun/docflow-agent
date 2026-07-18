"""LLM-first semantic planning with a deterministic safety fallback.

The public interface deliberately returns only retrieval queries and evidence
requirements.  It cannot produce document facts, so all rendered claims still
pass through retrieval and the existing quality gates.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable

from packages.schemas.document_intent import DocumentRequestKind
from packages.schemas.document_job import DocumentFormat
from packages.schemas.document_planning import SemanticDocumentPlan


class SemanticDocumentPlanner:
    """Plan document research and sections from one small, validated interface."""

    def __init__(self, llm_call: Callable[[str], str | None] | None = None):
        self._llm_call = llm_call

    def plan(
        self,
        *,
        topic: str,
        output_format: DocumentFormat,
        request_kind: DocumentRequestKind,
    ) -> SemanticDocumentPlan:
        # Market-investment decks need a materially different research plan from a
        # generic "market analysis" request.  Letting a small model turn this
        # into broad industry queries is how navigation pages and generic primers
        # previously entered an A-share deck.
        if self._is_a_share_market_topic(topic):
            return self._a_share_market_plan(topic)

        fallback = self._fallback_plan(topic, request_kind)
        candidate = self._llm_plan(topic, output_format, request_kind)
        if candidate is None:
            return fallback
        return candidate.model_copy(update={"topic": topic, "planning_source": "llm"})

    @staticmethod
    def _is_a_share_market_topic(topic: str) -> bool:
        normalized = re.sub(r"\s+", "", topic or "").lower()
        return "a股" in normalized or "沪深股市" in normalized

    @staticmethod
    def _a_share_market_plan(topic: str) -> SemanticDocumentPlan:
        """Prefer primary-market evidence for A-share investment research."""
        return SemanticDocumentPlan(
            topic=topic,
            planning_source="domain_fallback",
            queries=[
                {"angle": "市场运行", "query": "A股 市场运行 成交额 指数 2025 交易所 数据"},
                {"angle": "资金与估值", "query": "A股 ETF 两融 北向资金 估值 2025 官方 数据"},
                {"angle": "上市公司质量", "query": "证监会 2025 上市公司 分红 回购 并购重组 数据"},
                {
                    "angle": "政策与监管",
                    "query": "site:csrc.gov.cn 2025 资本市场 工作会议 新国九条 1+N",
                },
                {"angle": "风险变量", "query": "A股 市场 风险 流动性 估值 宏观变量 2025 研究报告"},
            ],
            sections=[
                {"title": "市场表现与交易活跃度", "evidence_requirement": "指数、成交或市值数据"},
                {"title": "资金面与估值", "evidence_requirement": "ETF、两融或估值口径"},
                {"title": "政策与上市公司质量", "evidence_requirement": "监管政策、分红或回购数据"},
                {"title": "行业主线与市场结构", "evidence_requirement": "行业或公司层面证据"},
                {"title": "情景、风险与投资者关注点", "evidence_requirement": "可监测风险变量"},
            ],
        )

    def _llm_plan(
        self,
        topic: str,
        output_format: DocumentFormat,
        request_kind: DocumentRequestKind,
    ) -> SemanticDocumentPlan | None:
        if self._llm_call is None:
            return None
        prompt = (
            "你是文档研究规划器。仅返回 JSON，不要解释或写正文。\n"
            "你的输出只允许包含 queries 和 sections；不得给出事实、数据、结论或引用。\n"
            "queries 为 3 到 5 个对象，每个对象包含 angle 与 query。query 必须针对主题的"
            "技术、标准、原始资料或具体场景，禁止通用的‘行业影响’、‘市场规模’占位查询。\n"
            "sections 为 3 到 8 个对象，每个对象包含 title 与 evidence_requirement。"
            "title 必须是与主题直接相关的章节名称，evidence_requirement 说明该章节需要哪类证据。\n"
            f"格式：{output_format.value}；主题：{topic}；任务类型：{request_kind.value}。"
        )
        try:
            raw = self._llm_call(prompt)
            if not raw:
                return None
            data = json.loads(_strip_json_fence(raw))
            candidate = SemanticDocumentPlan(topic=topic, **data)
        except (TypeError, ValueError, json.JSONDecodeError):
            return None
        if self._is_valid_candidate(candidate, topic):
            return candidate
        return None

    @staticmethod
    def _is_valid_candidate(plan: SemanticDocumentPlan, topic: str) -> bool:
        if len({item.query for item in plan.queries}) < 3:
            return False
        if len({item.title for item in plan.sections}) < 3:
            return False
        forbidden = ("行业影响", "市场规模", "趋势 2025")
        if any(any(marker in item.query for marker in forbidden) for item in plan.queries):
            return False
        latin_tokens = re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}", topic)
        if latin_tokens and not any(
            token.lower() in item.query.lower() for token in latin_tokens for item in plan.queries
        ):
            return False
        return True

    @staticmethod
    def _fallback_plan(topic: str, request_kind: DocumentRequestKind) -> SemanticDocumentPlan:
        if request_kind is DocumentRequestKind.TECHNICAL_TUTORIAL:
            queries = [
                {"angle": "技术分类", "query": f"{topic} 技术分类 检测方法 原理"},
                {"angle": "标准资料", "query": f"{topic} 国家标准 行业标准 技术规范"},
                {"angle": "工程应用", "query": f"{topic} 工程应用 适用条件 局限"},
            ]
            sections = [
                {"title": "主题范围与检测对象", "evidence_requirement": "定义与适用范围"},
                {"title": "类型、机理或关键要素", "evidence_requirement": "技术分类"},
                {"title": "方法与适用条件", "evidence_requirement": "原理与边界"},
                {"title": "实施与核验要点", "evidence_requirement": "工程实践或标准"},
            ]
        elif request_kind is DocumentRequestKind.DECISION_COMPARISON:
            queries = [
                {"angle": "比较维度", "query": f"{topic} 选型 对比 技术参数"},
                {"angle": "适用边界", "query": f"{topic} 适用场景 限制"},
                {"angle": "权威依据", "query": f"{topic} 官方文档 标准"},
            ]
            sections = [
                {"title": "决策范围", "evidence_requirement": "需求与约束"},
                {"title": "方案对比", "evidence_requirement": "可比较参数"},
                {"title": "选型建议", "evidence_requirement": "适用边界"},
            ]
        else:
            queries = [
                {"angle": "核心资料", "query": f"{topic} 官方资料 技术报告"},
                {"angle": "具体场景", "query": f"{topic} 应用案例 实践"},
                {"angle": "风险边界", "query": f"{topic} 限制 风险 规范"},
            ]
            sections = [
                {"title": "主题概述", "evidence_requirement": "定义与范围"},
                {"title": "关键发现", "evidence_requirement": "可核验证据"},
                {"title": "应用与边界", "evidence_requirement": "案例或限制"},
            ]
        return SemanticDocumentPlan(topic=topic, queries=queries, sections=sections)


def _strip_json_fence(value: str) -> str:
    return re.sub(r"^```(?:json)?\s*|\s*```$", "", value.strip(), flags=re.IGNORECASE)
