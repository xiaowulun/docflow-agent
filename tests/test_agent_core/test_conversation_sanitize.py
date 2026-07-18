"""Current ConversationAgent contracts.

The prior file tested the retired compose_* workflow.  Document planning and
execution now live in OfficeTaskRunner/DocumentJob; these tests keep the chat
boundary focused on routing, safe text handling, and evidence discipline.
"""

import json
import time
from types import SimpleNamespace

import packages.agent_core.conversation as conversation_module
from packages.agent_core.conversation import ConversationAgent
from packages.schemas.conversation import Session, SessionStatus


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
    monkeypatch.setattr(
        agent,
        "_search_office_sources",
        lambda *_args: [
            {"results": [{"title": "资料一", "snippet": "AI 图像识别案例"}]},
            {"results": [{"title": "资料二", "snippet": "AI 自动化方法"}]},
            {"results": [{"title": "资料三", "snippet": "AI 试点效率提升"}]},
        ],
    )
    monkeypatch.setattr(
        agent,
        "_synthesize_office_structure",
        lambda *_args: {
            "title": "AI 行业影响",
            "subtitle": "基于公开资料整理",
            "slides": [
                {
                    "title": "背景",
                    "body": (
                        "官方资料说明，AI 图像识别方法可用于标准化质检案例；实施前需要明确"
                        "样本范围、准确率口径、人工复核机制与持续监控方案。"
                    ),
                    "layout": "statement",
                },
                {
                    "title": "场景",
                    "body": (
                        "试点案例显示自动化质检可以缩短重复检查时间，但应先验证效率提升的"
                        "计算口径，并记录异常样本和人工干预比例。"
                    ),
                    "layout": "section",
                },
                {
                    "title": "方法",
                    "body": (
                        "落地时应先建立数据采集、模型训练、离线评估和灰度发布流程；每个阶段"
                        "都要定义负责人、验收指标与回滚条件。"
                    ),
                    "layout": "system",
                },
                {
                    "title": "风险",
                    "body": (
                        "模型输出可能受到数据漂移和场景变化影响，因此需要设置人工抽检、错误"
                        "归因和定期再训练方法，避免把单次试点结果直接扩大。"
                    ),
                    "layout": "matrix",
                },
                {
                    "title": "建议",
                    "body": (
                        "下一步应选择一个边界清晰的业务流程开展试点，连续跟踪质量、时效与"
                        "成本指标，并用复盘方法在事实验证后再决定是否扩大部署范围。"
                    ),
                    "layout": "closing",
                },
            ],
        },
    )
    monkeypatch.setattr(agent, "_validate_ppt_plan", lambda **_kwargs: [])

    session = Session(title="测试", model="test")
    payload = agent._prepare_office_task_payload(
        session,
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
    assert sections[0]["layout"] == "three_forces"
    assert sections[0]["metrics"] == [{"value": "40%"}]


def test_technical_tutorial_uses_domain_queries_and_rejects_web_noise():
    agent = ConversationAgent.__new__(ConversationAgent)

    queries = agent._build_fallback_office_queries(
        "HALCON 快速入门",
        "帮我写一份关于 HALCON 快速入门的 PPT，要求图文并茂",
        "overview",
    )
    evidence = agent._collect_evidence_points(
        [
            {
                "results": [
                    {
                        "title": "HALCON 官方文档：HDevelop 入门",
                        "snippet": "学习图像读取、阈值分割和区域测量的基础操作。",
                    },
                    {
                        "title": "FineBI 数据分析知识库",
                        "snippet": "展开全部 Image 85 免费复制代码 %203%208%",
                    },
                    {
                        "title": "机器学习图像分类指南",
                        "snippet": "本教程介绍通用数据集的训练和评估流程。",
                    },
                ]
            }
        ],
        topic="HALCON 快速入门",
    )

    assert all("行业影响" not in query["query"] for query in queries)
    assert any("HDevelop" in query["query"] for query in queries)
    assert evidence == ["HALCON 官方文档：HDevelop 入门 学习图像读取、阈值分割和区域测量的基础操作"]


def test_technical_docx_uses_topic_specific_queries_and_rejects_encoded_or_malware_noise():
    agent = ConversationAgent.__new__(ConversationAgent)

    queries = agent._build_fallback_office_queries(
        "工业检测缺陷类型以及检测方法",
        "帮我做一份报告 这个报告是“工业检测缺陷类型以及检测方法”",
        "overview",
        {"request_kind": "technical_tutorial"},
    )
    evidence = agent._collect_evidence_points(
        [
            {
                "results": [
                    {
                        "title": "工业产品缺陷的检测方法",
                        "snippet": "工业检测可结合目视检查、无损检测与机器视觉等方法。",
                    },
                    {
                        "title": "Page 31 - Demo",
                        "snippet": "%uff0d%u66f8%u9053%u5927%u5206%u5e02",
                    },
                    {
                        "title": "Automated Malware Analysis Report",
                        "snippet": "Generated by Joe Sandbox",
                    },
                ]
            }
        ],
        topic="工业检测缺陷类型以及检测方法",
    )

    assert all("行业影响" not in query["query"] for query in queries)
    assert all("HDevelop" not in query["query"] for query in queries)
    assert evidence == ["工业产品缺陷的检测方法 工业检测可结合目视检查、无损检测与机器视觉等方法"]


def test_metrics_ignore_url_encoded_percentages_without_a_metric_label():
    agent = ConversationAgent.__new__(ConversationAgent)

    metrics = agent._extract_metrics_from_evidence("FineBI 数据分析知识库 %203%203%208%203%2016%")

    assert metrics == []


def test_metrics_keep_the_supported_metric_label_instead_of_assuming_growth():
    agent = ConversationAgent.__new__(ConversationAgent)

    metrics = agent._extract_metrics_from_evidence("官方测试显示，缺陷识别准确率达到 95%。")

    assert metrics == [{"value": "95%", "label": "准确率", "detail": "根据公开资料"}]


def test_metrics_extract_supported_a_share_market_indicators():
    agent = ConversationAgent.__new__(ConversationAgent)

    metrics = agent._extract_metrics_from_evidence(
        "2025年A股全年成交额达到420万亿元，总市值站上100万亿元，上市公司现金分红规模达到2.4万亿元。"
    )

    assert metrics == [
        {"value": "420万亿元", "label": "成交额", "detail": "根据公开资料"},
        {"value": "100万亿元", "label": "总市值", "detail": "根据公开资料"},
    ]


def test_a_share_evidence_filter_excludes_foreign_market_data():
    """A temporary LLM outage must not turn global-market search hits into an A-share deck."""
    agent = ConversationAgent.__new__(ConversationAgent)
    source_packets = [
        {
            "results": [
                {
                    "title": "世界主要成熟证券市场数据",
                    "snippet": (
                        "韩国高斯达克股票总市值404.63万亿韩元，上市公司总数1793家，"
                        "本月股票交易额136.02万亿韩元，加拿大创业板市场数据同步更新。"
                    ),
                },
                {
                    "title": "2025年A股收官",
                    "snippet": (
                        "2025年A股全年成交额达到420万亿元并创纪录，总市值站上100万亿元。"
                        "市场交投活跃度提升，但估值和盈利修复节奏仍需持续跟踪。"
                        "该统计口径来自年度公开市场资料，可用于观察交易规模与风险偏好变化。"
                    ),
                },
            ]
        }
    ]

    records = agent._collect_presentation_evidence_records(source_packets, topic="A股市场分析")

    assert [record["title"] for record in records] == ["2025年A股收官"]


def test_presentation_evidence_records_deduplicate_same_page_and_similar_snippets():
    agent = ConversationAgent.__new__(ConversationAgent)
    source_packets = [
        {
            "results": [
                {
                    "title": "A股年度数据",
                    "url": "https://example.com/a-share?utm_source=search",
                    "snippet": (
                        "A股市场成交额、总市值和上市公司回报数据已经披露，统计口径、"
                        "覆盖范围与风险边界可供投资研究复核，并需要结合时间范围、行业结构"
                        "和流动性变化持续跟踪，避免以单日数据替代长期判断。"
                    ),
                },
                {
                    "title": "A股年度数据转载",
                    "url": "https://example.com/a-share#copy",
                    "snippet": (
                        "A股市场成交额、总市值和上市公司回报数据已经披露，统计口径、"
                        "覆盖范围与风险边界可供投资研究复核，并需要结合时间范围、行业结构"
                        "和流动性变化持续跟踪，避免以单日数据替代长期判断。"
                    ),
                },
            ]
        }
    ]

    records = agent._collect_presentation_evidence_records(source_packets, topic="A股市场分析")

    assert len(records) == 1


def test_ppt_plan_rejects_duplicate_slide_content(monkeypatch):
    agent = ConversationAgent.__new__(ConversationAgent)
    body = "公开市场资料说明成交、估值和流动性变化需要结合统计口径、时间范围与风险边界持续复核。"
    slides = [
        {"title": "市场表现", "body": body, "key_message": "基于公开数据跟踪市场变化。"},
        {"title": "资金面", "body": body, "key_message": "基于公开数据跟踪市场变化。"},
        {
            "title": "行业结构",
            "body": body + "行业分化需要进一步观察。",
            "key_message": "行业结构需要分层研究。",
        },
        {
            "title": "政策环境",
            "body": body + "政策影响需要结合执行节奏判断。",
            "key_message": "政策传导需持续核验。",
        },
        {
            "title": "风险提示",
            "body": body + "风险偏好变化可能放大短期波动。",
            "key_message": "风险变量需要持续跟踪。",
        },
    ]
    monkeypatch.setattr(agent, "_collect_evidence_points", lambda *_args, **_kwargs: [body] * 3)

    issues = agent._validate_ppt_plan(
        topic="A股市场分析", user_input="做一份PPT", slides=slides, source_packets=[]
    )

    assert "第 2 页：与第 1 页内容重复" in issues


def test_a_share_fallback_refuses_to_create_a_generic_deck_when_evidence_is_thin():
    agent = ConversationAgent.__new__(ConversationAgent)
    source_packets = [
        {
            "results": [
                {
                    "title": "2025年A股市场运行",
                    "snippet": (
                        "2025年A股全年成交额达到420万亿元并创纪录，总市值站上100万亿元。"
                        "该公开资料仅覆盖市场成交与市值口径，不能支撑完整的市场分析结论。"
                        "需要补充资金、行业、公司质量及风险变量的独立证据后才能形成成品。"
                    ),
                }
            ]
        }
    ]

    structure = agent._build_fallback_office_structure(
        "A股市场分析", source_packets, "pptx", "research"
    )

    assert structure["slides"] == []


def test_streaming_model_without_a_first_chunk_exits_thinking_state(monkeypatch):
    class SilentStream:
        def __init__(self):
            self._has_waited = False

        def __iter__(self):
            return self

        def __next__(self):
            time.sleep(0.03)
            if self._has_waited:
                raise StopIteration
            self._has_waited = True
            return SimpleNamespace(choices=[])

        def close(self):
            return None

    agent = ConversationAgent.__new__(ConversationAgent)
    agent.client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **_kwargs: SilentStream()))
    )
    agent.model = "test"
    monkeypatch.setattr(agent, "_completion_options", lambda **_kwargs: {})
    monkeypatch.setattr(
        conversation_module, "MODEL_STREAM_FIRST_CHUNK_TIMEOUT_S", 0.01, raising=False
    )

    session = Session(title="测试", model="test")
    events = list(agent.chat_stream(session, "帮我做一份关于A股市场市场分析的ppt"))

    assert session.status is SessionStatus.ERROR
    assert any("模型流响应超时" in event for event in events)
    assert events[-1] == "\0DONE\0"


def test_streaming_model_connection_timeout_exits_thinking_state(monkeypatch):
    def slow_create(**_kwargs):
        time.sleep(0.03)
        return iter(())

    agent = ConversationAgent.__new__(ConversationAgent)
    agent.client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=slow_create))
    )
    agent.model = "test"
    monkeypatch.setattr(agent, "_completion_options", lambda **_kwargs: {})
    monkeypatch.setattr(conversation_module, "MODEL_STREAM_OPEN_TIMEOUT_S", 0.01)

    session = Session(title="测试", model="test")
    events = list(agent.chat_stream(session, "帮我做一份关于A股市场市场分析的ppt"))

    assert session.status is SessionStatus.ERROR
    assert any("模型流连接超时" in event for event in events)
    assert events[-1] == "\0DONE\0"


def test_ppt_plan_rejects_a_kpi_layout_without_supported_metrics(monkeypatch):
    agent = ConversationAgent.__new__(ConversationAgent)
    body = "本页基于公开资料梳理市场运行机制、资金结构与投资者需要持续跟踪的风险变量。"
    slides = [
        {
            "title": f"第{index}页",
            "body": body,
            "key_message": "研究应以可核验信息为基础。",
            "items": ["机制观察", "资料核验", "风险跟踪"],
            "layout": "kpi",
            "metrics": [],
            "source": "来源：S1",
        }
        for index in range(1, 6)
    ]
    monkeypatch.setattr(agent, "_collect_evidence_points", lambda *_args, **_kwargs: [body] * 3)

    issues = agent._validate_ppt_plan(
        topic="A股市场分析",
        user_input="做一份PPT",
        slides=slides,
        source_packets=[],
    )

    assert any("KPI 版式缺少至少两项可核验指标" in issue for issue in issues)


def test_ppt_quality_gate_blocks_halcon_plan_with_scraped_noise(monkeypatch):
    agent = ConversationAgent.__new__(ConversationAgent)
    resolver = SimpleNamespace(
        resolve_office_request_context=lambda *_args: {
            "topic": "HALCON 快速入门",
            "focus": "overview",
            "clarification_message": "",
            "research_artifact": None,
        }
    )
    monkeypatch.setattr(agent, "_office_request_resolver", lambda: resolver)
    monkeypatch.setattr(
        agent,
        "_search_office_sources",
        lambda *_args: [
            {
                "query": "HALCON 快速入门",
                "results": [
                    {
                        "title": "FineBI 数据分析知识库",
                        "snippet": "展开全部 Image 85 免费复制代码 %203%208%",
                    }
                ],
            }
        ],
    )
    monkeypatch.setattr(
        agent,
        "_synthesize_office_structure",
        lambda *_args: {
            "slides": [
                {
                    "title": "HALCON 应用案例",
                    "body": "展开全部 Image 85 %203% ['效率提升']",
                    "layout": "statement",
                }
            ]
        },
    )

    payload = agent._prepare_office_task_payload(
        Session(title="测试", model="test"),
        "帮我写一份关于 HALCON 快速入门的 PPT",
        "ppt",
    )

    assert "compose_payload" not in payload
    assert payload["clarification_mode"] == "task"
    assert "资料不足" in payload["clarification_message"]


def test_docx_quality_gate_blocks_scraped_noise_before_file_confirmation(monkeypatch):
    agent = ConversationAgent.__new__(ConversationAgent)
    resolver = SimpleNamespace(
        resolve_office_request_context=lambda *_args: {
            "topic": "工业检测缺陷类型以及检测方法",
            "focus": "overview",
            "clarification_message": "",
            "research_artifact": None,
            "document_intent": {"request_kind": "technical_tutorial"},
        }
    )
    monkeypatch.setattr(agent, "_office_request_resolver", lambda: resolver)
    monkeypatch.setattr(
        agent,
        "_search_office_sources",
        lambda *_args: [
            {
                "query": "工业检测缺陷类型以及检测方法 技术分类",
                "results": [
                    {
                        "title": "Page 31 - Demo",
                        "snippet": "%uff0d%u66f8%u9053%u5927%u5206%u5e02",
                    }
                ],
            }
        ],
    )
    monkeypatch.setattr(
        agent,
        "_synthesize_office_structure",
        lambda *_args: {
            "title": "工业检测缺陷类型以及检测方法",
            "sections": [{"title": "概述", "body": "Page 31 - Demo %uff0d%u66f8"}],
        },
    )

    session = Session(title="测试", model="test")
    payload = agent._prepare_office_task_payload(
        session,
        "帮我做一份报告 这个报告是“工业检测缺陷类型以及检测方法”",
        "docx",
    )

    assert "compose_payload" not in payload
    assert payload["clarification_mode"] == "task"
    assert "资料不足" in payload["clarification_message"]
    assert "第 4 页" not in payload["clarification_message"]

    response = agent._apply_direct_document_payload(
        session,
        doc_kind="docx",
        payload=payload,
        user_input="帮我做一份报告 这个报告是“工业检测缺陷类型以及检测方法”",
        response_started_at=0,
    )

    assert "确认执行" not in response
    assert session.status is SessionStatus.AWAITING_CONFIRMATION
    assert session.messages[-1].metadata["task_event"]["status"] == "awaiting_confirm"


def test_quality_gate_does_not_reask_scope_after_user_already_supplied_it():
    """Evidence gaps must not be presented as missing topic/scope information."""
    payload = ConversationAgent._build_quality_clarification_payload(
        topic="A股市场分析",
        focus="overview",
        doc_kind="ppt",
        quality_issues=["可用资料少于 3 条"],
        user_input="时间范围是2025-2026年，面向投资者，弄12页，最好有较多数据支撑",
    )

    assert "主题、范围和页数已经明确" in payload["clarification_message"]
    assert "时间范围与受众" not in payload["clarification_message"]


def test_ppt_plan_accepts_source_backed_market_slides_without_keyword_heuristics():
    agent = ConversationAgent.__new__(ConversationAgent)
    source_packets = [
        {
            "results": [
                {
                    "title": f"市场公开资料{index}",
                    "snippet": (
                        "A股公开资料披露市场运行情况、统计口径、覆盖范围与适用边界，可供投资研究复核。"
                    ),
                }
            ]
        }
        for index in range(3)
    ]
    slide_bodies = [
        "本页梳理市场成交与指数运行情况，明确统计口径、时间范围和投资研究中需要持续复核的基础数据，并记录数据修订影响、样本覆盖差异以及不同市场阶段的波动特征。",
        "本页聚焦资金流向与流动性变化，说明机构配置、交易活跃度和风险偏好之间需要交叉验证的关系，并识别流动性冲击、融资余额变化和资金期限错配风险。",
        "本页分析估值与盈利匹配情况，避免将短期估值波动直接解释为企业长期价值的变化，并结合盈利预期变化、现金流质量与行业竞争格局进行复核。",
        "本页梳理行业结构与轮动线索，强调样本覆盖、行业分类口径和公司质量需要同步观察，并避免以单一公司外推，同时跟踪产业周期和利润分配差异。",
        "本页列出政策传导与风险变量，说明数据更新时间、执行节奏和外部冲击应纳入后续监测，并准备情景应对方案、风险阈值和定期复核机制。",
    ]
    slides = [
        {"title": f"第{index}页", "body": body, "layout": "statement"}
        for index, body in enumerate(slide_bodies, start=1)
    ]

    issues = agent._validate_ppt_plan(
        topic="A股市场分析",
        user_input="面向投资者的市场分析PPT",
        slides=slides,
        source_packets=source_packets,
    )

    assert issues == []


def test_navigation_heavy_search_result_is_not_used_as_document_evidence():
    agent = ConversationAgent.__new__(ConversationAgent)

    assert agent._is_low_signal_source_sentence(
        "专家：A股市场融券规则 移动版 网页版 首页 快讯 新闻 要闻 金融 评论 "
        "数据资讯 盯盘面 看资金 沪市主板 深市主板 科创板"
    )


def test_ppt_plan_rejects_scraped_web_copy_and_repeated_bodies():
    agent = ConversationAgent.__new__(ConversationAgent)
    source_packets = [
        {
            "results": [
                {"title": f"资料{index}", "snippet": "公开市场资料说明指数、资金和估值口径。"}
            ]
        }
        for index in range(3)
    ]
    slides = [
        {
            "title": f"第{index}页",
            "body": "市场分析 ## 主要任务 播报 编辑 市场分析的主要任务是分析预测需求量和供给量。",
            "layout": "statement",
        }
        for index in range(1, 6)
    ]

    issues = agent._validate_ppt_plan(
        topic="A股市场分析",
        user_input="做一份PPT",
        slides=slides,
        source_packets=source_packets,
    )

    assert any("网页抓取噪声" in issue for issue in issues)


def test_office_payload_uses_source_backed_llm_composition_for_formal_task(monkeypatch):
    agent = ConversationAgent.__new__(ConversationAgent)
    body = (
        "A股公开资料显示，市场制度、资金工具和上市公司回报持续改善，投资者仍需结合盈利、"
        "估值、流动性与风险偏好进行交叉验证，避免把单一政策或短期成交变化当作长期结论，"
        "并将公司现金流、治理记录和股东回报纳入持续复核。"
    )
    slides = [
        {
            "title": f"研究页{index}",
            "key_message": f"以第{index}组可核验数据约束市场判断。",
            "body": f"{body} 本页补充第{index}项独立观察，避免将同一资料重复用于不同分析结论。",
            "items": ["制度改善", "资金工具扩容", "盈利与估值复核"],
            "layout": "statement",
            "source": "来源：S1",
            "speaker_notes": body,
        }
        for index in range(1, 12)
    ]
    slides[1]["layout"] = "chart"
    slides[1]["chart"] = {
        "title": "示例数据",
        "series_name": "数量",
        "categories": ["期初", "期末"],
        "values": [4100, 5400],
    }
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({"slides": slides})))]
    )
    agent.client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **_kwargs: response))
    )
    agent.model = "test"
    monkeypatch.setattr(agent, "_completion_options", lambda **_kwargs: {})
    packets = [
        {
            "results": [
                {
                    "title": f"官方资料{index}",
                    "url": f"https://www.csrc.gov.cn/example-{index}",
                    "snippet": (
                        f"A股公开资料第{index}项说明市场制度、资金工具或上市公司回报的不同观察维度，"
                        "并强调需要结合盈利、估值、流动性与风险偏好进行交叉验证，避免短期结论，"
                        "同时记录样本范围、统计时间和数据修订可能带来的解释差异。"
                    ),
                }
            ]
        }
        for index in range(5)
    ]

    structure = agent._synthesize_office_structure(
        "A股市场分析",
        packets,
        "pptx",
        "research",
        {},
        {},
        "面向投资者，12页",
    )

    assert len(structure["slides"]) == 11
    assert structure["slides"][1]["chart"]["values"] == [4100, 5400]
    assert all(slide["source"].startswith("来源：S") for slide in structure["slides"])


def test_a_share_ppt_falls_back_when_source_composition_times_out(monkeypatch):
    agent = ConversationAgent.__new__(ConversationAgent)

    def raise_timeout(**_kwargs):
        raise RuntimeError("model request timed out")

    agent.client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=raise_timeout))
    )
    agent.model = "test"
    monkeypatch.setattr(agent, "_completion_options", lambda **_kwargs: {})
    packets = [
        {
            "results": [
                {
                    "title": f"官方资料{index}",
                    "url": f"https://www.csrc.gov.cn/example-{index}",
                    "snippet": (
                        f"A股公开资料第{index}项从不同维度说明市场制度、资金工具和上市公司回报，"
                        "投资者仍需结合盈利、估值、流动性与风险偏好进行交叉验证，避免短期结论，"
                        "并把样本范围、统计时间和数据修订纳入后续研究的解释边界。"
                        f"第{index}项资料还补充说明应持续跟踪行业分化、公司质量和政策执行节奏。"
                    ),
                }
            ]
        }
        for index in range(8)
    ]

    structure = agent._synthesize_office_structure(
        "A股市场分析", packets, "pptx", "research", {}, {}, "面向投资者，9页"
    )

    assert len(structure["slides"]) == 8
    assert all(slide["source"].startswith("来源：S") for slide in structure["slides"])


def test_qualitative_deck_confirmation_lowers_only_the_evidence_count_threshold(monkeypatch):
    agent = ConversationAgent.__new__(ConversationAgent)
    body = (
        "这是一段基于公开资料整理的市场结构分析，说明观察框架、判断边界与"
        "投资者应持续跟踪的风险变量，并强调不能将短期波动直接推导为长期趋势，"
        "应结合企业盈利、估值、流动性和政策执行情况进行持续核验。"
    )
    slides = [
        {
            "title": f"分析页{index}",
            "key_message": f"以第{index}项证据边界约束市场观察。",
            "body": f"{body} 本页聚焦第{index}项独立观察变量，并避免将其与其他页面结论混用。",
            "items": ["观察市场结构", "核验资料口径", "持续跟踪风险"],
            "source": "来源：S1",
        }
        for index in range(5)
    ]
    monkeypatch.setattr(agent, "_collect_evidence_points", lambda *_args, **_kwargs: [body])

    issues = agent._validate_ppt_plan(
        topic="A股市场分析",
        user_input="确认先制作不依赖量化数据的说明版",
        slides=slides,
        source_packets=[],
    )

    assert issues == []


def test_prepare_office_payload_keeps_search_outage_recoverable_with_user_sources(monkeypatch):
    agent = ConversationAgent.__new__(ConversationAgent)
    resolver = SimpleNamespace(
        resolve_office_request_context=lambda *_args: {
            "topic": "A股市场分析",
            "focus": "overview",
            "clarification_message": "",
            "research_artifact": None,
            "document_intent": {},
        }
    )
    monkeypatch.setattr(agent, "_office_request_resolver", lambda: resolver)
    monkeypatch.setattr(
        agent,
        "_search_office_sources",
        lambda *_args: [{"query": "A股市场统计", "results": [], "error": "未配置 TAVILY_API_KEY"}],
    )

    payload = agent._prepare_office_task_payload(
        Session(title="测试", model="test"),
        "制作一份A股市场分析PPT，面向投资者，共12页",
        "ppt",
    )

    assert payload["clarification_mode"] == "task"
    assert "资料检索暂时不可用" in payload["clarification_message"]
    assert "上传文件或粘贴资料链接" in payload["clarification_message"]
    assert "error" not in payload


def test_clarification_resume_keeps_original_ppt_topic_when_researching(monkeypatch):
    """A follow-up must refine the existing task, never become part of its title."""
    agent = ConversationAgent.__new__(ConversationAgent)
    resolver = SimpleNamespace(
        resolve_office_request_context=lambda *_args: {
            "topic": "A股市场市场分析的 补充修改要求：2025-2026年",
            "focus": "overview",
            "clarification_message": "",
            "research_artifact": None,
            "document_intent": {},
        }
    )
    monkeypatch.setattr(agent, "_office_request_resolver", lambda: resolver)
    searched_topics: list[str] = []
    monkeypatch.setattr(
        agent,
        "_search_office_sources",
        lambda _session, topic, *_args: (
            searched_topics.append(topic)
            or [
                {
                    "results": [
                        {
                            "title": f"{topic}资料{index}",
                            "snippet": (
                                "公开市场统计显示相关指数增长12%，并披露成交额、估值口径、"
                                "样本范围和风险提示，供投资者进行对比分析。"
                            ),
                        }
                    ]
                }
                for index in range(3)
            ]
        ),
    )
    monkeypatch.setattr(
        agent,
        "_synthesize_office_structure",
        lambda *_args: {
            "title": "A股市场分析",
            "slides": [
                {
                    "title": f"第{index}页",
                    "body": (
                        f"本页基于公开市场数据说明第{index}类指数、资金、行业或估值变化，"
                        "并明确统计口径、时间范围、样本边界和面向投资者的策略含义，"
                        "同时说明需要持续复核的数据来源和风险因素。"
                    ),
                    "layout": "statement",
                }
                for index in range(1, 6)
            ],
        },
    )

    payload = agent._prepare_office_task_payload(
        Session(title="测试", model="test"),
        "做一份关于A股市场市场分析的ppt\n补充修改要求：时间范围是2025-2026年，面向投资者，弄6页",
        "ppt",
        topic_override="A股市场分析",
    )

    assert searched_topics == ["A股市场分析"]
    assert payload["topic"] == "A股市场分析"
    assert payload["compose_payload"]["title"] == "A股市场分析"
    assert len(payload["compose_payload"]["slides"]) == 5


def test_prepare_payload_uses_semantic_plan_for_retrieval_and_section_titles(monkeypatch):
    agent = ConversationAgent.__new__(ConversationAgent)
    semantic_plan = {
        "queries": [
            {"angle": "技术分类", "query": "工业检测 缺陷分类"},
            {"angle": "检测原理", "query": "工业检测 检测方法 原理"},
            {"angle": "标准", "query": "工业检测 技术规范"},
            {"angle": "实施", "query": "工业检测 实施 质量控制"},
            {"angle": "核验", "query": "工业检测 结果核验 误差"},
        ],
        "sections": [
            {"title": "检测对象", "evidence_requirement": "定义"},
            {"title": "缺陷分类", "evidence_requirement": "分类"},
            {"title": "检测方法", "evidence_requirement": "方法"},
            {"title": "实施要点", "evidence_requirement": "实践"},
            {"title": "核验边界", "evidence_requirement": "限制"},
        ],
        "planning_source": "llm",
    }
    resolver = SimpleNamespace(
        resolve_office_request_context=lambda *_args: {
            "topic": "工业检测缺陷类型以及检测方法",
            "focus": "overview",
            "clarification_message": "",
            "research_artifact": None,
            "document_intent": {"request_kind": "technical_tutorial"},
        },
        plan_document_semantics=lambda **_kwargs: semantic_plan,
    )
    monkeypatch.setattr(agent, "_office_request_resolver", lambda: resolver)

    def search(_session, _topic, _input, _kind, _focus, _intent, plan):
        assert plan is semantic_plan
        return [
            {
                "query": item["query"],
                "results": [
                    {
                        "title": item["angle"],
                        "snippet": (
                            "工业检测技术资料说明，检测对象需要先定义材料、工况与允许误差；"
                            "不同缺陷应选择匹配的成像、测量和判定方法，并通过标准样件验证重复性、"
                            "准确性与现场适用边界。实施过程还应保留原始记录、复核机制和异常处置流程。"
                        ),
                    }
                ],
            }
            for item in plan["queries"]
        ]

    monkeypatch.setattr(agent, "_search_office_sources", search)
    monkeypatch.setattr(agent, "_validate_docx_plan", lambda **_kwargs: [])

    payload = agent._prepare_office_task_payload(
        Session(title="测试", model="test"),
        "帮我做一份报告 这个报告是“工业检测缺陷类型以及检测方法”",
        "docx",
    )

    assert payload["semantic_plan"]["planning_source"] == "llm"
    assert payload["research_summary"]["queries"] == [
        item["query"] for item in semantic_plan["queries"]
    ]
    assert [item["title"] for item in payload["compose_payload"]["data"]["sections"]] == [
        "检测对象",
        "缺陷分类",
        "检测方法",
        "实施要点",
        "核验边界",
    ]


def test_halcon_tutorial_structure_uses_technical_learning_arc():
    agent = ConversationAgent.__new__(ConversationAgent)
    source_packets = [
        {
            "results": [
                {
                    "title": "HALCON 官方文档：HDevelop 入门",
                    "snippet": "HDevelop 用于开发与调试机器视觉应用。",
                },
                {
                    "title": "HALCON 图像采集教程",
                    "snippet": "示例说明如何读取图像并显示处理结果。",
                },
                {
                    "title": "HALCON 区域分割与测量",
                    "snippet": "通过阈值分割和区域特征完成测量任务。",
                },
                {
                    "title": "HALCON 形状匹配示例",
                    "snippet": "使用形状匹配定位目标并输出匹配结果。",
                },
                {
                    "title": "HALCON 练习项目",
                    "snippet": "将图像读取、预处理与测量串成可复现实操流程。",
                },
            ]
        }
    ]

    structure = agent._build_fallback_office_structure(
        "HALCON 快速入门",
        source_packets,
        "pptx",
        "overview",
    )
    titles = [slide["title"] for slide in structure["slides"]]
    content = "\n".join(slide["body"] for slide in structure["slides"])

    assert titles == [
        "HALCON 快速入门学习目标",
        "开发环境与核心对象",
        "图像读取与预处理",
        "分割、测量与匹配",
        "练习路径与下一步",
    ]
    assert "行业影响" not in content
    assert "%203%" not in content


def test_docx_quality_gate_rejects_sparse_report_plan():
    agent = ConversationAgent.__new__(ConversationAgent)
    source_packets = [
        {
            "results": [
                {"title": "OpenAI 官方资料", "snippet": "OpenAI 提供模型与开发者平台。"},
                {"title": "Anthropic 官方资料", "snippet": "Anthropic 提供 Claude 模型与 API。"},
                {"title": "模型安全资料", "snippet": "模型部署需要评估可靠性与安全边界。"},
            ]
        }
    ]
    structure = {
        "sections": [
            {"title": "概述", "body": "两家公司均提供大模型。"},
            {"title": "总结", "body": "后续持续关注。"},
        ]
    }

    issues = agent._validate_docx_plan(
        topic="OpenAI 与 Anthropic",
        structure=structure,
        source_packets=source_packets,
    )

    assert any("章节数量" in issue or "正文" in issue for issue in issues)
