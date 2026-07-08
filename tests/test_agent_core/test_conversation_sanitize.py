from packages.agent_core import conversation as conversation_module
from packages.agent_core.conversation import ConversationAgent
from packages.schemas.conversation import Message, ResearchArtifact, Session, SessionStatus, ToolCallInfo


def test_sanitize_assistant_text_removes_dsml_tags():
    agent = ConversationAgent.__new__(ConversationAgent)

    content = (
        "看起来布局方式不太理想\n\n"
        "<|DSML|><|tool_calls|>\n"
        "<|DSML|><|invoke name=\"clear_pptx\"|>\n"
        "正文保留"
    )

    cleaned = agent._sanitize_assistant_text(content)

    assert "DSML" not in cleaned
    assert "tool_calls" not in cleaned
    assert "invoke name" not in cleaned
    assert "正文保留" in cleaned


def test_sanitize_assistant_text_strips_markdown_marks():
    agent = ConversationAgent.__new__(ConversationAgent)

    cleaned = agent._sanitize_assistant_text("## 标题\n这是 **重点**，也是 `代码`。")

    assert "##" not in cleaned
    assert "**" not in cleaned
    assert "`" not in cleaned
    assert "标题" in cleaned
    assert "重点" in cleaned


def test_extract_direct_ppt_topic_from_user_prompt():
    agent = ConversationAgent.__new__(ConversationAgent)

    topic = agent._extract_direct_ppt_topic("帮我做一个人工智能发展的ppt 要精美一点")

    assert topic == "人工智能发展"


def test_extract_direct_ppt_topic_strips_presentation_modifiers():
    agent = ConversationAgent.__new__(ConversationAgent)

    topic = agent._extract_direct_ppt_topic("帮我做一份可以用来演讲展示的 关于ai发展的ppt")

    assert topic == "ai发展"


def test_extract_direct_docx_topic_from_user_prompt():
    agent = ConversationAgent.__new__(ConversationAgent)

    topic = agent._extract_direct_docx_topic("帮我写一个人工智能发展的word报告")

    assert topic == "人工智能发展"


def test_extract_direct_docx_topic_rejects_placeholder_topic():
    agent = ConversationAgent.__new__(ConversationAgent)

    topic = agent._extract_direct_docx_topic("不对 想做一个word")

    assert topic is None


def test_extract_direct_docx_topic_ignores_past_tense_creation_phrase():
    agent = ConversationAgent.__new__(ConversationAgent)

    topic = agent._extract_direct_docx_topic("基于上述 就比较新的且好用的TTS模型 做过word文档讲解")

    assert topic is None


def test_extract_direct_docx_topic_ignores_other_past_tense_creation_phrases():
    agent = ConversationAgent.__new__(ConversationAgent)

    assert agent._extract_direct_docx_topic("把刚才的内容整理过word版本说明") is None
    assert agent._extract_direct_docx_topic("之前生成过word报告草稿") is None
    assert agent._extract_direct_docx_topic("这个主题我写过word总结") is None


def test_extract_direct_ppt_topic_rejects_placeholder_topic():
    agent = ConversationAgent.__new__(ConversationAgent)

    topic = agent._extract_direct_ppt_topic("那就做一个ppt")

    assert topic is None


def test_placeholder_topic_rejects_generic_document_labels():
    agent = ConversationAgent.__new__(ConversationAgent)

    assert agent._is_placeholder_topic("通用文档")
    assert agent._is_placeholder_topic("办公文档")
    assert agent._is_placeholder_topic("演示文稿")


def test_analyze_office_request_can_fallback_to_llm_topic(monkeypatch):
    agent = ConversationAgent.__new__(ConversationAgent)

    monkeypatch.setattr(agent, "_infer_office_focus", lambda _user_input: "overview")
    monkeypatch.setattr(
        agent,
        "_infer_topic_with_llm",
        lambda user_input, **kwargs: "AI Agent 行业",
    )
    monkeypatch.setattr(agent, "_build_office_clarification_message", lambda *args, **kwargs: None)

    analysis = agent._analyze_office_request("我想做一个给老板汇报的 AI Agent 行业 word", "docx")

    assert analysis is not None
    assert analysis["topic"] == "AI Agent 行业"


def test_analyze_office_request_does_not_fallback_for_kind_only_request(monkeypatch):
    agent = ConversationAgent.__new__(ConversationAgent)

    monkeypatch.setattr(agent, "_infer_office_focus", lambda _user_input: "overview")
    monkeypatch.setattr(
        agent,
        "_infer_topic_with_llm",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("should not call llm")),
    )

    analysis = agent._analyze_office_request("我现在想要做一个word文档", "docx")

    assert analysis is None


def test_analyze_office_request_falls_back_after_rejecting_false_docx_topic(monkeypatch):
    agent = ConversationAgent.__new__(ConversationAgent)

    monkeypatch.setattr(agent, "_infer_office_focus", lambda _user_input: "overview")
    monkeypatch.setattr(
        agent,
        "_infer_topic_with_llm",
        lambda user_input, **kwargs: "较新的开源TTS模型",
    )
    monkeypatch.setattr(agent, "_build_office_clarification_message", lambda *args, **kwargs: None)

    analysis = agent._analyze_office_request(
        "基于上述 就比较新的且好用的TTS模型 做过word文档讲解",
        "docx",
    )

    assert analysis is not None
    assert analysis["topic"] == "较新的开源TTS模型"


def test_extract_research_topic_can_fallback_to_llm(monkeypatch):
    agent = ConversationAgent.__new__(ConversationAgent)

    monkeypatch.setattr(
        agent,
        "_infer_topic_with_llm",
        lambda user_input, **kwargs: "AI Agent 企业落地",
    )

    topic = agent._extract_research_topic("帮我查一下，先不要做文档")

    assert topic == "AI Agent 企业落地"


def test_user_references_previous_research_accepts_based_on_above_phrases():
    agent = ConversationAgent.__new__(ConversationAgent)

    assert agent._user_references_previous_research("基于上述内容做一个word文档")
    assert agent._user_references_previous_research("根据上述整理成PPT")
    assert not agent._user_references_previous_research("帮我单独做一个word文档")


def test_extract_direct_ppt_topic_prefers_filename_reference():
    agent = ConversationAgent.__new__(ConversationAgent)

    topic = agent._extract_direct_ppt_topic(
        "当前的ai发展.pptx生成出来的有问题，帮我重新生成一版"
    )

    assert topic == "ai发展"


def test_is_research_request():
    agent = ConversationAgent.__new__(ConversationAgent)

    assert agent._is_research_request("帮我做一个人工智能发展的研究报告ppt")
    assert not agent._is_research_request("帮我做一个人工智能发展的ppt 要精美一点")


def test_build_system_prompt_is_docflow_office_focused():
    agent = ConversationAgent.__new__(ConversationAgent)

    prompt = agent._build_system_prompt()

    assert "你是 DocFlow" in prompt
    assert "Office 文档与 PDF 办公任务" in prompt
    assert "不要先走 md 草稿保存心智" in prompt
    assert "极简的 pi agent" not in prompt
    assert "创建 PPT 时，默认优先使用 add_pptx_slide_with_layout" not in prompt


def test_handle_knowledge_ppt_request_sets_nonzero_response_ms(monkeypatch):
    agent = ConversationAgent.__new__(ConversationAgent)
    session = Session(title="test", model="m")

    monkeypatch.setattr(agent, "_search_office_sources", lambda *args: [{"query": "q", "angle": "背景定义", "results": []}])
    monkeypatch.setattr(
        agent,
        "_synthesize_office_structure",
        lambda topic, source_packets, output_format, focus: {
            "title": topic,
            "subtitle": "基于公开资料整理",
            "sections": [{"title": "研究背景", "body": "• 要点一\n• 要点二"}],
        },
    )
    monkeypatch.setattr(
        agent,
        "_execute_logged_tool_batch",
        lambda session, assistant_content, tool_specs: [
            {"success": True, "file_path": "人工智能发展.pptx", "total_slides": 10}
        ],
    )

    times = iter([10.2, 10.5, 10.6, 10.9, 11.0, 11.1, 11.4])
    monkeypatch.setattr(conversation_module, "perf_counter", lambda: next(times))

    reply = agent._handle_knowledge_ppt_request(session, "帮我做一个人工智能发展的ppt 要精美一点", 10.0)

    assert "10 页" in reply
    assert session.messages[-1].metadata["response_ms"] == 1400
    assert session.messages[-1].metadata["processing_mode"] == "evidence_ppt"
    assert session.messages[-1].metadata["content_focus"] == "overview"
    assert session.messages[-1].metadata["task_event"]["status"] == "done"
    assert session.messages[-1].metadata["task_event"]["steps"][0]["label"] == "确认主题与范围"


def test_handle_knowledge_ppt_request_sets_research_mode(monkeypatch):
    agent = ConversationAgent.__new__(ConversationAgent)
    session = Session(title="test", model="m")

    monkeypatch.setattr(agent, "_search_office_sources", lambda *args: [{"query": "q", "angle": "趋势挑战", "results": []}])
    monkeypatch.setattr(
        agent,
        "_synthesize_office_structure",
        lambda topic, source_packets, output_format, focus: {
            "title": f"{topic}研究报告",
            "subtitle": "基于公开资料整理",
            "sections": [{"title": "研究背景", "body": "• 要点一\n• 要点二"}],
        },
    )
    monkeypatch.setattr(
        agent,
        "_execute_logged_tool_batch",
        lambda session, assistant_content, tool_specs: [
            {"success": True, "file_path": "人工智能发展.pptx", "total_slides": 4}
        ],
    )

    times = iter([10.3, 10.6, 10.7, 11.0, 11.1, 11.4, 12.2])
    monkeypatch.setattr(conversation_module, "perf_counter", lambda: next(times))

    reply = agent._handle_knowledge_ppt_request(session, "帮我做一个人工智能发展的研究报告ppt", 10.0)

    assert "研究型 PPT" in reply
    assert session.messages[-1].metadata["processing_mode"] == "evidence_ppt"
    assert session.messages[-1].metadata["content_focus"] == "research"


def test_build_fallback_office_queries_adds_research_evidence():
    agent = ConversationAgent.__new__(ConversationAgent)

    overview_queries = agent._build_fallback_office_queries("人工智能发展", "帮我做一个人工智能发展的ppt", "overview")
    research_queries = agent._build_fallback_office_queries("人工智能发展", "帮我做一个人工智能发展的研究报告ppt", "research")

    assert len(research_queries) > len(overview_queries)
    assert any(item["angle"] == "权威资料" for item in research_queries)


def test_estimate_office_query_budget_adapts_to_task_complexity():
    agent = ConversationAgent.__new__(ConversationAgent)

    quick = agent._estimate_office_query_budget(
        "AI",
        "帮我快速做一个 AI 概览 ppt",
        "pptx",
        "overview",
    )
    deep = agent._estimate_office_query_budget(
        "Computer Use Agent 行业研究",
        "帮我做一个全面、系统、用于汇报答辩的研究型 PPT",
        "pptx",
        "research",
    )

    assert quick == 3
    assert deep == 6


def test_prepare_office_task_payload_requires_clarification_for_regen_without_changes():
    agent = ConversationAgent.__new__(ConversationAgent)
    session = Session(title="test", model="m")

    payload = agent._prepare_office_task_payload(
        session,
        "当前的ai发展.pptx生成出来的有问题，帮我重新生成一版，你有什么无法具体确认的你可以问我",
        "ppt",
    )

    assert payload is not None
    assert payload["topic"] == "ai发展"
    assert "clarification_message" in payload
    assert "当前版本《ai发展》有问题" in payload["clarification_message"]


def test_resolve_direct_document_request_asks_for_topic_when_doc_kind_is_clear():
    agent = ConversationAgent.__new__(ConversationAgent)
    session = Session(title="test", model="m")

    payloads = iter([None, None])
    agent._prepare_office_task_payload = lambda *_args, **_kwargs: next(payloads)

    doc_kind, payload = agent._resolve_direct_document_request(session, "想做一个word")

    assert doc_kind == "docx"
    assert payload is not None
    assert "clarification_message" in payload
    assert payload["clarification_mode"] == "chat"
    assert "你想做什么主题的？" in payload["clarification_message"]


def test_resolve_direct_document_request_prefers_explicit_docx_kind():
    agent = ConversationAgent.__new__(ConversationAgent)
    session = Session(title="test", model="m")
    called_doc_kinds = []

    def fake_prepare(_session, _user_input, doc_kind):
        called_doc_kinds.append(doc_kind)
        return None

    agent._prepare_office_task_payload = fake_prepare

    doc_kind, payload = agent._resolve_direct_document_request(session, "我现在想要做一个word文档")

    assert called_doc_kinds == ["docx"]
    assert doc_kind == "docx"
    assert payload is not None
    assert "可以，做 Word 文档 没问题。" in payload["clarification_message"]
    assert "你想做什么主题的？" in payload["clarification_message"]


def test_apply_direct_document_payload_keeps_initial_clarification_out_of_task_panel():
    agent = ConversationAgent.__new__(ConversationAgent)
    session = Session(title="test", model="m")

    reply = agent._apply_direct_document_payload(
        session,
        doc_kind="docx",
        payload={
            "topic": "当前主题",
            "focus": "overview",
            "clarification_message": "可以，做 Word 文档 没问题。\n\n你想做什么主题的？",
            "clarification_mode": "chat",
        },
        user_input="我想做一个word文档",
        response_started_at=1.0,
    )

    assert "你想做什么主题的？" in reply
    assert session.status == SessionStatus.IDLE
    assert "task_event" not in session.messages[-1].metadata
    assert "office_intent_clarification_payload" in session.messages[-1].metadata


def test_resume_pending_office_intent_clarification_can_build_pending_plan(monkeypatch):
    agent = ConversationAgent.__new__(ConversationAgent)
    session = Session(title="test", model="m")
    session.messages.append(
        Message(
            role="assistant",
            content="请先补充主题、场景和篇幅。",
            metadata={
                "office_intent_clarification_payload": {
                    "doc_kind": "docx",
                    "focus": "overview",
                    "original_user_input": "我想做一个word文档",
                }
            },
        )
    )
    captured = {}

    def fake_prepare(_session, merged_input, doc_kind):
        captured["merged_input"] = merged_input
        captured["doc_kind"] = doc_kind
        return {
            "topic": "AI 应用汇报",
            "focus": "overview",
            "user_input": merged_input,
            "plan_display": "主题：AI 应用汇报",
            "compose_payload": {"file_path": "/tmp/ai.docx"},
            "stage_timings_ms": {"retrieval": 10, "synthesis": 20},
            "research_summary": {"query_count": 1, "source_count": 2, "queries": ["AI 应用"]},
        }

    monkeypatch.setattr(agent, "_prepare_office_task_payload", fake_prepare)
    monkeypatch.setattr(
        agent,
        "_create_office_pending_message",
        lambda **kwargs: Message(
            role="assistant",
            content="我已经整理好《AI 应用汇报》的Word 报告计划。你确认后，我再正式创建文件并写入内容。",
            metadata={"task_event": {"status": "awaiting_confirm", "task_id": "office_docx_ai"}},
        ),
    )

    reply = agent._resume_pending_office_intent_clarification(
        session,
        session.messages[-1],
        "主题是AI应用，给老板汇报，8页左右",
        1.0,
    )

    assert captured["doc_kind"] == "docx"
    assert "我想做一个word文档" in captured["merged_input"]
    assert "主题是AI应用" in captured["merged_input"]
    assert reply.metadata["task_event"]["status"] == "awaiting_confirm"


def test_build_office_task_context_prefers_structured_topic():
    agent = ConversationAgent.__new__(ConversationAgent)

    context = agent._build_office_task_context(
        user_input="做一个 word",
        doc_kind="docx",
        topic="当前主题",
        compose_payload={
            "topic": "AI Agent 行业研究",
            "file_path": "/tmp/ai-agent.docx",
        },
    )

    assert context["output_target"]["title"] == "AI Agent 行业研究"
    assert "AI Agent 行业研究" in context["input_sources"][0]["detail"]


def test_has_revision_detail_covers_page_and_layout_feedback():
    agent = ConversationAgent.__new__(ConversationAgent)

    assert agent._has_revision_detail("把第4页换成具体数据，再补一张市场规模图表")
    assert agent._has_revision_detail("排版太挤了，目录页留白太多，结尾换成总结页")
    assert not agent._has_revision_detail("那你给我生成ppt呀")


def test_create_office_clarification_message_includes_task_event():
    agent = ConversationAgent.__new__(ConversationAgent)

    message = agent._create_office_clarification_message(
        doc_kind="ppt",
        topic="ai发展",
        focus="overview",
        clarification_message="收到，你说当前版本《ai发展》有问题。具体要改哪些？",
        original_user_input="当前的ai发展.pptx生成出来的有问题，帮我重新生成一版",
        response_started_at=1.0,
    )

    task_event = message.metadata["task_event"]
    assert task_event["status"] == "awaiting_confirm"
    assert task_event["confirmation_request"]["kind"] == "ambiguity_resolution"
    assert task_event["steps"][0]["label"] == "确认主题与范围"
    assert task_event["runtime_mode"] == "document"
    assert task_event["execution_path"] == "research_then_document"
    assert task_event["output_target"]["output_format"] == "pptx"


def test_create_office_pending_message_includes_document_context():
    agent = ConversationAgent.__new__(ConversationAgent)

    message = agent._create_office_pending_message(
        doc_kind="ppt",
        topic="ai发展",
        focus="overview",
        user_input="帮我做一个关于 ai 发展的演讲 PPT",
        plan_display="主题：AI 发展\n执行计划：\n1. 背景",
        compose_payload={
            "file_path": "ai发展.pptx",
            "topic": "ai发展",
            "sections": [{"title": "背景"}],
        },
        stage_timings_ms={"retrieval": 1200, "synthesis": 600},
        research_summary={"query_count": 3, "source_count": 8, "queries": ["AI 发展 趋势"]},
        response_started_at=1.0,
    )

    task_event = message.metadata["task_event"]
    assert task_event["runtime_mode"] == "document"
    assert task_event["execution_path"] == "research_then_document"
    assert task_event["artifact_kind"] == "pptx"
    assert task_event["output_target"]["file_path"] == "ai发展.pptx"
    assert task_event["input_sources"][1]["kind"] == "research"


def test_build_office_progress_event_uses_compact_stage_labels():
    agent = ConversationAgent.__new__(ConversationAgent)

    event = agent._build_office_progress_event(
        "ppt",
        "ai发展",
        "overview",
        "synthesis",
        user_input="帮我做个 AI 发展的 PPT",
    )

    assert event["message"] == "正在整理内容结构..."
    assert [step["label"] for step in event["steps"]] == ["检索资料", "整理内容结构", "生成PPT"]
    assert [step["status"] for step in event["steps"]] == ["done", "active", "pending"]


def test_handle_research_request_stores_research_artifact(monkeypatch):
    agent = ConversationAgent.__new__(ConversationAgent)
    session = Session(title="test", model="m")

    monkeypatch.setattr(
        agent,
        "_search_research_sources",
        lambda session, topic, user_input: [
            {
                "query": "AI Agent 行业 趋势",
                "angle": "趋势挑战",
                "results": [
                    {
                        "title": "趋势 1",
                        "url": "https://example.com/1",
                        "snippet": "AI Agent 正在快速进入企业场景。",
                    }
                ],
            }
        ],
    )
    monkeypatch.setattr(
        agent,
        "_synthesize_research_brief",
        lambda topic, user_input, source_packets: {
            "summary": "已完成 AI Agent 行业资料梳理。",
            "key_points": ["企业采用速度加快", "平台化趋势明显"],
            "references": [
                {
                    "title": "趋势 1",
                    "url": "https://example.com/1",
                    "note": "支持行业趋势判断",
                }
            ],
        },
    )

    reply = agent._handle_research_request(
        session,
        "帮我收集一下 AI Agent 行业资料，先不要做文档",
        1.0,
    )

    assert "核心要点" in reply
    metadata = session.messages[-1].metadata
    assert metadata["processing_mode"] == "research_summary"
    artifact = ResearchArtifact.model_validate(metadata["research_artifact"])
    assert artifact.topic == "AI Agent 行业"
    assert artifact.references[0].title == "趋势 1"


def test_prepare_office_task_payload_reuses_latest_research_artifact(monkeypatch):
    agent = ConversationAgent.__new__(ConversationAgent)
    session = Session(title="test", model="m")
    artifact = ResearchArtifact(
        topic="AI Agent 行业",
        user_goal="帮我收集一下 AI Agent 行业资料，先不要做文档",
        summary="已完成资料梳理。",
        key_points=["企业采用速度加快"],
        queries=["AI Agent 行业 趋势"],
        references=[],
        source_packets=[
            {
                "query": "AI Agent 行业 趋势",
                "angle": "趋势挑战",
                "results": [
                    {
                        "title": "趋势 1",
                        "url": "https://example.com/1",
                        "snippet": "AI Agent 正在快速进入企业场景。",
                    }
                ],
            }
        ],
    )
    session.messages.append(
        Message(
            role="assistant",
            content="已完成 AI Agent 行业资料梳理。",
            metadata={
                "processing_mode": "research_summary",
                "research_artifact": artifact.model_dump(mode="json"),
            },
        )
    )

    monkeypatch.setattr(
        agent,
        "_search_office_sources",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("should not search again")),
    )
    monkeypatch.setattr(
        agent,
        "_synthesize_office_structure",
        lambda topic, source_packets, output_format, focus, deck_mode="": {
            "title": topic,
            "subtitle": "基于公开资料整理",
            "sections": [{"title": "行业背景", "body": "• 企业采用速度加快\n• 平台化趋势明显"}],
        },
    )
    monkeypatch.setattr(agent, "_normalize_ppt_sections", lambda *args, **kwargs: args[1])

    payload = agent._prepare_office_task_payload(
        session,
        "基于刚才的资料做一个 AI Agent 行业 PPT",
        "ppt",
    )

    assert payload is not None
    assert payload["topic"] == "AI Agent 行业"
    assert payload["research_summary"]["reused"] is True
    assert payload["compose_payload"]["file_path"].endswith(".pptx")


def test_prepare_office_task_payload_reuses_latest_research_artifact_for_based_on_above(monkeypatch):
    agent = ConversationAgent.__new__(ConversationAgent)
    session = Session(title="test", model="m")
    artifact = ResearchArtifact(
        topic="较新的开源TTS模型",
        user_goal="帮我检索一下TTS比较新的且好用的开源模型",
        summary="已完成资料梳理。",
        key_points=["开源TTS模型持续演进"],
        queries=["最新开源TTS模型 2025"],
        references=[],
        source_packets=[
            {
                "query": "最新开源TTS模型 2025",
                "angle": "技术现状",
                "results": [
                    {
                        "title": "TTS 趋势 1",
                        "url": "https://example.com/tts-1",
                        "snippet": "较新的开源TTS模型在多语言和可控性上持续提升。",
                    }
                ],
            }
        ],
    )
    session.messages.append(
        Message(
            role="assistant",
            content="已完成 TTS 资料梳理。",
            metadata={
                "processing_mode": "research_summary",
                "research_artifact": artifact.model_dump(mode="json"),
            },
        )
    )

    monkeypatch.setattr(
        agent,
        "_search_office_sources",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("should not search again")),
    )
    monkeypatch.setattr(
        agent,
        "_synthesize_office_structure",
        lambda topic, source_packets, output_format, focus, deck_mode="": {
            "title": topic,
            "summary": "基于公开资料整理",
            "sections": [{"heading": "模型概览", "paragraphs": ["较新的开源TTS模型持续演进。"]}],
        },
    )

    payload = agent._prepare_office_task_payload(
        session,
        "基于上述 就比较新的且好用的TTS模型 做过word文档讲解",
        "docx",
    )

    assert payload is not None
    assert payload["topic"] == "较新的开源TTS模型"
    assert payload["research_summary"]["reused"] is True
    assert payload["compose_payload"]["file_path"].endswith(".docx")


def test_build_local_final_reply_fallback_prefers_clarification_guidance():
    agent = ConversationAgent.__new__(ConversationAgent)
    session = Session(title="test", model="m")
    session.messages.append(
        Message(
            role="assistant",
            content="收到，你说当前版本《ai发展》有问题。具体要改哪些？",
            metadata={
                "task_event": {
                    "status": "awaiting_confirm",
                    "confirmation_request": {
                        "kind": "ambiguity_resolution",
                    },
                }
            },
        )
    )

    fallback = agent._build_local_final_reply_fallback(session)

    assert "补充具体修改方向" in fallback


def test_sanitize_source_snippet_removes_headings_and_urls():
    agent = ConversationAgent.__new__(ConversationAgent)

    cleaned = agent._sanitize_source_snippet(
        "## What are **computer use models** https://example.com/path Skip to content"
    )

    assert "##" not in cleaned
    assert "**" not in cleaned
    assert "http" not in cleaned
    assert "Skip to content" not in cleaned
    assert "What are computer use models" in cleaned


def test_low_signal_source_sentence_filters_cta_and_disclaimer():
    agent = ConversationAgent.__new__(ConversationAgent)

    assert agent._is_low_signal_source_sentence("👉 如果 Codex 可以在你工作的同時幫你整理三個 app 的資訊，你最希望它整合哪些工具")
    assert agent._is_low_signal_source_sentence("非经华为技术有限公司书面同意，任何单位和个人不得擅自摘抄")
    assert agent._is_low_signal_source_sentence("通过 安装Chrome扩展，或直接在网页上传文件即可使用")
    assert agent._is_low_signal_source_sentence("目前我已经进行了5个并行搜索，获得了大量相关信息")
    assert agent._is_low_signal_source_sentence("logo openvela. 登录社区云. openvela. 零基础必看")
    assert agent._is_low_signal_source_sentence("qq_34419312 3505人浏览 2025-05-16 09:00:00")
    assert agent._is_low_signal_source_sentence("本报告版权属于中国信息通信研究院，并受法律保护")


def test_low_signal_source_url_filters_social_domains():
    agent = ConversationAgent.__new__(ConversationAgent)

    assert agent._is_low_signal_source_url("https://www.facebook.com/example")
    assert agent._is_low_signal_source_url("https://blog.csdn.net/example/article/details/1")
    assert not agent._is_low_signal_source_url("https://openai.com/index/computer-using-agent/")


def test_build_fallback_office_structure_omits_source_prefixes():
    agent = ConversationAgent.__new__(ConversationAgent)

    structure = agent._build_fallback_office_structure(
        "computer use",
        [
            {
                "angle": "技术现状",
                "results": [
                    {
                        "title": "OpenAI Computer Use",
                        "snippet": "来源提到：## What are computer use models",
                        "raw_content": "Computer use models can operate a graphical user interface.",
                    }
                ],
            }
        ],
        "pptx",
        "research",
    )

    body = "\n".join(section["body"] for section in structure["sections"])
    assert "来源提到" not in body
    assert "##" not in body


def test_build_fallback_office_structure_filters_irrelevant_sources():
    agent = ConversationAgent.__new__(ConversationAgent)

    structure = agent._build_fallback_office_structure(
        "computer use",
        [
            {
                "angle": "技术现状",
                "query": "computer use 核心技术 最新进展 代表性成果",
                "results": [
                    {
                        "title": "无关的高性能互联白皮书",
                        "snippet": "先进封装的演进面临瓶颈问题，板级和集群级高性能互联网络将在未来AI系统中发挥重要作用",
                        "raw_content": "非经华为技术有限公司书面同意，任何单位和个人不得擅自摘抄。",
                    },
                    {
                        "title": "Computer Use 开发进展",
                        "snippet": "Computer use agent can operate graphical interfaces and complete multi-step tasks.",
                        "raw_content": "Computer use systems increasingly rely on multimodal reasoning and action grounding.",
                    },
                ],
            }
        ],
        "pptx",
        "research",
    )

    body = "\n".join(section["body"] for section in structure["sections"])
    assert "高性能互联" not in body


def test_collect_office_references_prefers_clean_note_sentence():
    agent = ConversationAgent.__new__(ConversationAgent)

    references = agent._collect_office_references(
        [
            {
                "angle": "机构资料",
                "query": "ai发展 官方报告 机构研究 白皮书 统计数据",
                "results": [
                    {
                        "title": "人工智能发展报告",
                        "url": "https://example.org/report.pdf",
                        "snippet": "本报告版权属于中国信息通信研究院，并受法律保护。人工智能产业规模持续增长。",
                        "raw_content": "",
                    }
                ],
            }
        ]
    )

    assert references[0]["note"] == "人工智能产业规模持续增长"


def test_sanitize_ppt_bullet_removes_source_metadata_noise():
    agent = ConversationAgent.__new__(ConversationAgent)

    cleaned = agent._sanitize_ppt_bullet(
        "qq_34419312 3505人浏览 2025-05-16 09:00:00 李宏毅：AI 要跨越卢比孔河了吗"
    )

    assert "qq_" not in cleaned
    assert "3505人浏览" not in cleaned
    assert "2025-05-16" not in cleaned

    citation_cleaned = agent._sanitize_ppt_bullet(
        "随着人工智能（artificial intelligence，AI）的发展，人工智能伦理在国内外都成为了各界讨论和研究的核心议题之一（Moor，2006）"
    )

    assert "artificial intelligence" not in citation_cleaned
    assert "Moor" not in citation_cleaned


def test_normalize_ppt_sections_filters_navigation_and_username_noise():
    agent = ConversationAgent.__new__(ConversationAgent)

    sections = agent._normalize_ppt_sections(
        "ai发展",
        [
            {
                "title": "发展历程与关键节点",
                "body": "• logo openvela. 登录社区云. openvela. 零基础必看\n• qq_34419312 3505人浏览 2025-05-16 09:00:00",
                "background": "FFFFFF",
            }
        ],
        "overview",
        [
            {
                "angle": "发展历程",
                "query": "ai发展 发展历程 关键里程碑",
                "results": [
                    {
                        "title": "AI 发展史中的关键里程碑",
                        "snippet": "本报告详细梳理了AI领域的关键里程碑事件，包括早期概念的形成、学科的建立、技术的突破以及应用的演进。",
                        "raw_content": "AI从概念提出走向学科建立，再到深度学习推动的大规模应用，是一条持续加速的演进路径。",
                    }
                ],
            }
        ],
    )

    body = sections[0]["body"]
    assert "openvela" not in body.casefold()
    assert "qq_" not in body.casefold()
    assert "关键里程碑事件" in body or "持续加速的演进路径" in body
    assert "华为技术有限公司" not in body


def test_normalize_ppt_sections_dedupes_overlapping_application_slides():
    agent = ConversationAgent.__new__(ConversationAgent)

    sections = agent._normalize_ppt_sections(
        "ai发展",
        [
            {
                "title": "AI应用从工具走向智能体",
                "body": "• 2025年“人工智能+”行业标杆案例荟萃：80个经典案例，涵盖五大方向\n• 2025年被业界视为AI-First应用爆发之年",
                "background": "FFFFFF",
            },
            {
                "title": "行业标杆案例加速产业融合",
                "body": "• 2025年“人工智能+”行业标杆案例荟萃：80个经典案例，涵盖五大方向\n• 案例集旨在推动AI成果深度融入产业",
                "background": "FFFFFF",
            },
        ],
        "overview",
        [],
    )

    assert len(sections) == 2
    first_body = sections[0]["body"]
    second_body = sections[1]["body"]
    assert first_body.count("80个经典案例") == 1
    assert second_body.count("80个经典案例") == 0
    assert "推动AI成果深度融入产业" in second_body


def test_normalize_ppt_sections_injects_metric_dashboard_for_presentation():
    agent = ConversationAgent.__new__(ConversationAgent)

    sections = agent._normalize_ppt_sections(
        "ai发展",
        [
            {
                "title": "主题背景与核心定义",
                "body": "• ai发展 已成为当前值得重点关注的研究主题。",
                "background": "FFFFFF",
            },
            {
                "title": "核心技术与当前进展",
                "body": "• 核心技术通常由基础能力、系统工程和成本效率三条线共同决定上限。",
                "background": "FFFFFF",
            },
        ],
        "overview",
        [
            {
                "angle": "机构资料",
                "query": "ai发展 官方报告 机构研究 白皮书 统计数据",
                "results": [
                    {
                        "title": "AI 市场报告",
                        "snippet": "中国AI产业规模突破7000亿元人民币，保持年增20%以上的强劲态势。",
                        "raw_content": "全球AI产品和服务市场规模有望达到7800亿美元。AI软硬件市场将以40%至55%的年增长率持续增长。",
                    }
                ],
            }
        ],
        deck_mode="presentation",
    )

    assert any(section.get("layout") == "chart_focus" for section in sections)


def test_build_api_messages_compacts_tool_payloads():
    agent = ConversationAgent.__new__(ConversationAgent)
    session = Session(title="test", model="m")
    long_section = "这是一段很长的正文。" * 120
    long_raw = "原始检索内容。" * 200

    session.messages.extend(
        [
            Message(role="user", content="帮我做一个人工智能发展的ppt"),
            Message(
                role="assistant",
                content="我先整理资料并生成 PPT。",
                tool_calls=[
                    ToolCallInfo(
                        id="call_1",
                        name="compose_pptx_presentation",
                        arguments={
                            "file_path": "人工智能发展.pptx",
                            "topic": "人工智能发展",
                            "subtitle": "基于公开资料整理",
                            "sections": [
                                {"title": "发展历程", "body": long_section},
                                {"title": "产业应用", "body": long_section},
                            ],
                            "references": [{"title": "OpenAI", "url": "https://openai.com"}],
                        },
                    )
                ],
            ),
            Message(
                role="tool",
                tool_name="web_search",
                tool_call_id="call_1",
                content=conversation_module._json_dumps(
                    {
                        "count": 1,
                        "results": [
                            {
                                "title": "人工智能发展趋势",
                                "url": "https://example.com/ai",
                                "raw_content": long_raw,
                            }
                        ],
                    }
                ),
            ),
        ]
    )

    api_messages = agent._build_api_messages(session)
    assistant_tool_call = api_messages[2]["tool_calls"][0]["function"]["arguments"]
    tool_content = api_messages[3]["content"]

    assert "section_count" in assistant_tool_call
    assert long_section[:200] not in assistant_tool_call
    assert "snippet" in tool_content
    assert long_raw[:200] not in tool_content


def test_select_tools_for_turn_limits_office_requests():
    agent = ConversationAgent.__new__(ConversationAgent)

    tools = agent._select_tools_for_turn("帮我做一个关于 AI 的研究报告 PPT")
    names = {tool["function"]["name"] for tool in tools}

    assert "compose_pptx_presentation" in names
    assert "web_search" in names
    assert "write_content" not in names
    assert "generate_image" not in names


def test_select_tools_for_turn_limits_draft_requests():
    agent = ConversationAgent.__new__(ConversationAgent)

    tools = agent._select_tools_for_turn("帮我润色这段文案并保存成草稿")
    names = {tool["function"]["name"] for tool in tools}

    assert "write_content" in names
    assert "edit_content" in names
    assert "compose_pptx_presentation" not in names


def test_infer_ppt_delivery_mode_distinguishes_research_and_presentation():
    agent = ConversationAgent.__new__(ConversationAgent)

    assert agent._infer_ppt_delivery_mode("帮我做一个关于 AI 的研究报告 PPT", "research") == "research_report"
    assert agent._infer_ppt_delivery_mode("帮我做一份可以演讲展示的 AI 发展 PPT", "overview") == "presentation"


def test_normalize_ppt_sections_enriches_weak_research_pages():
    agent = ConversationAgent.__new__(ConversationAgent)

    sections = agent._normalize_ppt_sections(
        "computer use",
        [
            {
                "title": "核心技术与当前进展",
                "body": "• Computer use agent can operate graphical interfaces.",
                "background": "FFFFFF",
            }
        ],
        "research",
        [
            {
                "angle": "技术现状",
                "query": "computer use 核心技术 最新进展 代表性成果",
                "results": [
                    {
                        "title": "Computer Use Progress",
                        "snippet": "Computer use systems increasingly rely on multimodal reasoning and action grounding.",
                        "raw_content": "Long-running tasks require state tracking, error recovery and human approval checkpoints.",
                    }
                ],
            }
        ],
    )

    body_lines = sections[0]["body"].splitlines()
    assert len(body_lines) >= 4
    assert "Computer use agent can operate graphical interfaces" in body_lines[0]
    assert any("multimodal reasoning" in line or "action grounding" in line for line in body_lines)
