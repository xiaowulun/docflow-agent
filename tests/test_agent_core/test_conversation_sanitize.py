"""Current ConversationAgent contracts.

The prior file tested the retired compose_* workflow.  Document planning and
execution now live in OfficeTaskRunner/DocumentJob; these tests keep the chat
boundary focused on routing, safe text handling, and evidence discipline.
"""

from types import SimpleNamespace

from packages.agent_core.conversation import ConversationAgent
from packages.schemas.conversation import Session


def test_sanitize_assistant_text_removes_tool_protocol_and_markdown():
    cleaned = ConversationAgent._sanitize_assistant_text(
        "## 标题\n<|DSML|><|tool_calls|>\n这是 **重点**，也是 `术语`。"
    )

    assert cleaned == "标题\n这是 重点，也是 术语。"


def test_direct_document_topic_extraction_rejects_kind_only_requests():
    agent = ConversationAgent.__new__(ConversationAgent)

    assert agent._extract_direct_ppt_topic("帮我做一个人工智能发展的ppt") == "人工智能发展"
    assert agent._extract_direct_docx_topic("帮我写一个人工智能发展的word报告") == "人工智能发展"
    assert agent._extract_direct_ppt_topic("那就做一个ppt") is None
    assert agent._extract_direct_docx_topic("不对 想做一个word") is None


def test_system_prompt_requires_evidence_confirmation_and_plain_delivery_text():
    agent = ConversationAgent.__new__(ConversationAgent)
    prompt = agent._build_system_prompt()

    assert "内容只能使用检索结果或用户资料支持的事实、数据和结论" in prompt
    assert "在任何文件写入前必须请用户确认" in prompt
    assert "最终回复必须是纯文本" in prompt
    assert "create_presentation_from_outline" in prompt


def test_prepare_office_payload_returns_clarification_before_research(monkeypatch):
    agent = ConversationAgent.__new__(ConversationAgent)
    resolver = SimpleNamespace(
        resolve_office_request_context=lambda *_args: {
            "topic": "AI 行业影响",
            "focus": "overview",
            "clarification_message": "请说明要修改的页数或内容。",
        }
    )
    monkeypatch.setattr(agent, "_office_request_resolver", lambda: resolver)
    monkeypatch.setattr(
        agent,
        "_search_office_sources",
        lambda *_args: (_ for _ in ()).throw(AssertionError("澄清前不得检索或写文件")),
    )

    result = agent._prepare_office_task_payload(
        Session(title="测试", model="test"),
        "重新生成",
        "ppt",
    )

    assert result == {
        "topic": "AI 行业影响",
        "focus": "overview",
        "clarification_message": "请说明要修改的页数或内容。",
    }


def test_prepare_ppt_payload_uses_dynamic_slide_spec_without_a_static_template(monkeypatch):
    agent = ConversationAgent.__new__(ConversationAgent)
    resolver = SimpleNamespace(
        resolve_office_request_context=lambda *_args: {
            "topic": "AI 行业影响",
            "focus": "overview",
            "clarification_message": "",
            "research_artifact": None,
        }
    )
    monkeypatch.setattr(agent, "_office_request_resolver", lambda: resolver)
    monkeypatch.setattr(agent, "_search_office_sources", lambda *_args: [])
    monkeypatch.setattr(
        agent,
        "_synthesize_office_structure",
        lambda *_args: {
            "title": "AI 行业影响",
            "subtitle": "基于公开资料整理",
            "slides": [
                {"title": "背景", "body": "已核验的事实", "layout": "statement"},
                {"title": "建议", "body": "先试点", "layout": "closing"},
            ],
        },
    )

    payload = agent._prepare_office_task_payload(
        Session(title="测试", model="test"),
        "做一份 AI PPT",
        "ppt",
    )

    assert payload["compose_payload"]["slides"][0]["layout"] == "statement"
    assert "template_id" not in payload["compose_payload"]


def test_empty_retrieval_never_invents_evidence_or_metrics():
    agent = ConversationAgent.__new__(ConversationAgent)

    assert agent._collect_evidence_points([]) == []
    structure = agent._build_fallback_office_structure("AI 行业影响", [], "pptx", "overview")
    body = "\n".join(slide["body"] for slide in structure["slides"])

    assert "公开资料显示" not in body
    assert "多个行业已经开始探索" not in body


def test_source_sanitization_removes_navigation_and_rejects_calls_to_action():
    agent = ConversationAgent.__new__(ConversationAgent)

    cleaned = agent._sanitize_source_snippet(
        "## What are **computer use models** https://example.com Skip to content"
    )

    assert cleaned == "What are computer use models"
    assert agent._is_low_signal_source_sentence(
        "👉 如果 Codex 可以帮你整理资讯，你最希望它整合哪些工具"
    )


def test_ppt_section_normalization_keeps_structured_layout_fields():
    agent = ConversationAgent.__new__(ConversationAgent)

    sections = agent._normalize_ppt_sections(
        "AI 行业影响",
        [{"title": "数据", "body": "已核验数据", "layout": "kpi", "metrics": [{"value": "40%"}]}],
        "overview",
    )

    assert sections[0]["title"] == "数据"
    assert sections[0]["layout"] == "kpi"
    assert sections[0]["metrics"] == [{"value": "40%"}]
