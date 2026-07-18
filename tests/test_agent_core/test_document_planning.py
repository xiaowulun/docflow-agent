import json

from packages.agent_core.document_planning import SemanticDocumentPlanner
from packages.schemas.document_intent import DocumentRequestKind
from packages.schemas.document_job import DocumentFormat


def test_llm_semantic_plan_controls_queries_and_sections_without_generating_facts():
    planner = SemanticDocumentPlanner(
        lambda _prompt: json.dumps(
            {
                "queries": [
                    {"angle": "缺陷分类", "query": "工业检测缺陷类型 表面 缺陷 结构缺陷"},
                    {"angle": "检测原理", "query": "工业检测 无损检测 机器视觉 检测方法 原理"},
                    {"angle": "标准", "query": "工业产品缺陷检测 国家标准 技术规范"},
                ],
                "sections": [
                    {"title": "检测对象与缺陷边界", "evidence_requirement": "定义"},
                    {"title": "缺陷类型与可观测特征", "evidence_requirement": "分类"},
                    {"title": "检测方法与适用条件", "evidence_requirement": "方法"},
                ],
            },
            ensure_ascii=False,
        )
    )

    plan = planner.plan(
        topic="工业检测缺陷类型以及检测方法",
        output_format=DocumentFormat.DOCX,
        request_kind=DocumentRequestKind.TECHNICAL_TUTORIAL,
    )

    assert plan.planning_source == "llm"
    assert [item.angle for item in plan.queries] == ["缺陷分类", "检测原理", "标准"]
    assert [item.title for item in plan.sections] == [
        "检测对象与缺陷边界",
        "缺陷类型与可观测特征",
        "检测方法与适用条件",
    ]


def test_invalid_llm_plan_falls_back_to_safe_deterministic_plan():
    planner = SemanticDocumentPlanner(lambda _prompt: "not-json")

    plan = planner.plan(
        topic="工业检测缺陷类型以及检测方法",
        output_format=DocumentFormat.DOCX,
        request_kind=DocumentRequestKind.TECHNICAL_TUTORIAL,
    )

    assert plan.planning_source == "fallback"
    assert len(plan.queries) >= 3
    assert len(plan.sections) >= 3


def test_a_share_market_plan_uses_market_specific_research_queries():
    planner = SemanticDocumentPlanner(lambda _prompt: "not-json")

    plan = planner.plan(
        topic="A股市场市场分析",
        output_format=DocumentFormat.PPTX,
        request_kind=DocumentRequestKind.GENERAL,
    )

    assert plan.planning_source == "domain_fallback"
    assert any("成交额" in item.query for item in plan.queries)
    assert any("site:csrc.gov.cn" in item.query for item in plan.queries)
