from docx import Document as WordDocument

from config import _PROJECT_ROOT, Settings
from packages.agent_core.tools import builtin
from packages.schemas.conversation import Session, ToolCallInfo
from packages.schemas.document import Document


def test_save_content_can_create_a_word_document(tmp_path, monkeypatch):
    document = Document(
        session_id="session-1",
        title="市场研究",
        content=(
            "# 结论\n有数据支撑的正文\n\n## 指标\n| 指标 | 结论 |\n| --- | --- |\n| 采用率 | 上升 |"
        ),
    )

    monkeypatch.setattr(type(builtin.settings), "output_dir", property(lambda _self: tmp_path))
    monkeypatch.setattr(builtin, "_get_session_content", lambda content_id: document)
    monkeypatch.setattr(
        builtin.get_document_store(),
        "mark_saved",
        lambda content_id, **kwargs: document.model_copy(
            update={
                "is_saved": True,
                "output_format": kwargs["output_format"],
                "file_path": kwargs["file_path"],
            }
        ),
    )

    result = builtin.save_content(document.id, format="docx")

    assert result["format"] == "docx"
    output_path = tmp_path / "市场研究.docx"
    assert output_path.exists()

    word = WordDocument(output_path)
    assert word.sections[0].header.paragraphs[0].text.startswith("DOCFLOW")
    assert "文档导航" in [paragraph.text for paragraph in word.paragraphs]
    assert word.styles["Heading 1"].font.color.rgb is not None
    assert word.styles["Normal"].font.name == "Times New Roman"
    assert len(word.tables) == 1


def test_word_output_strips_markdown_markers_and_uses_create_files_directory(tmp_path, monkeypatch):
    document = Document(
        session_id="session-1",
        title="**研究报告**",
        content="# **执行摘要**\n结论包含 _重点_、`术语` 和 [来源](https://example.com)。",
    )
    monkeypatch.setattr(type(builtin.settings), "output_dir", property(lambda _self: tmp_path))
    monkeypatch.setattr(builtin, "_get_session_content", lambda content_id: document)
    monkeypatch.setattr(
        builtin.get_document_store(),
        "mark_saved",
        lambda content_id, **kwargs: document.model_copy(update={"file_path": kwargs["file_path"]}),
    )

    result = builtin.save_content(document.id, format="docx")
    word = WordDocument(result["file_path"])
    text = "\n".join(paragraph.text for paragraph in word.paragraphs)

    assert "**" not in text
    assert "_重点_" not in text
    assert "`术语`" not in text
    assert "来源（https://example.com）" in text


def test_output_directory_is_project_create_files_directory():
    assert Settings().output_dir == _PROJECT_ROOT / "create_files"


def test_assistant_response_removes_markdown_delivery_shell():
    from packages.agent_core.conversation import ConversationAgent

    raw = "**文件路径：** `/tmp/create_files/report.docx`\n---\n### 文档内容概览"

    cleaned = ConversationAgent._sanitize_assistant_text(raw)

    assert cleaned == "文件路径：/tmp/create_files/report.docx\n文档内容概览"


def test_document_prompt_requires_search_and_file_write_confirmation():
    from packages.agent_core.conversation import ConversationAgent

    prompt = ConversationAgent.__new__(ConversationAgent)._build_system_prompt()

    assert "web_search" in prompt
    assert "docx" in prompt
    assert "文件写入前必须请用户确认" in prompt
    assert "render_document_template" in prompt
    assert "create_presentation_from_outline" in prompt
    assert "不使用静态 PPT 模板" in prompt


def test_render_document_template_uses_packaged_template_and_create_files(tmp_path, monkeypatch):
    template_path = tmp_path / "business_report.docx"
    template_path.touch()
    monkeypatch.setitem(
        builtin._DOCUMENT_TEMPLATES,
        "test_template",
        {
            "title": "测试模板",
            "description": "测试用",
            "path": template_path,
            "fields": ["title"],
        },
    )
    monkeypatch.setattr(type(builtin.settings), "output_dir", property(lambda _self: tmp_path))
    calls = {}
    monkeypatch.setattr(
        builtin,
        "merge_document",
        lambda source, output, data: (
            calls.update(source=source, output=output, data=data) or {"success": True}
        ),
    )
    monkeypatch.setattr(
        builtin,
        "view_docx",
        lambda *_args, **_kwargs: {"success": True, "data": {"paragraphs": 1}},
    )
    monkeypatch.setattr(builtin, "batch_docx", lambda *_args, **_kwargs: {"success": True})
    monkeypatch.setattr(builtin, "save_docx", lambda *_args, **_kwargs: {"success": True})

    result = builtin.render_document_template("test_template", {"title": "测试报告"})

    assert result["format"] == "docx"
    assert result["file_path"] == str(tmp_path / "测试报告.docx")
    assert calls["source"] == str(template_path)
    assert calls["data"] == {"title": "测试报告"}


def test_render_document_template_appends_dynamic_report_sections(tmp_path, monkeypatch):
    template_path = tmp_path / "business_report.docx"
    template_path.touch()
    monkeypatch.setitem(
        builtin._DOCUMENT_TEMPLATES,
        "test_template_with_sections",
        {
            "title": "测试模板",
            "description": "测试用",
            "path": template_path,
            "fields": ["title"],
        },
    )
    monkeypatch.setattr(type(builtin.settings), "output_dir", property(lambda _self: tmp_path))
    monkeypatch.setattr(
        builtin,
        "merge_document",
        lambda *_args, **_kwargs: {"success": True},
    )
    monkeypatch.setattr(
        builtin,
        "view_docx",
        lambda *_args, **_kwargs: {"success": True, "data": {"paragraphs": 9}},
    )
    calls = {}
    monkeypatch.setattr(
        builtin,
        "batch_docx",
        lambda file_path, commands: (
            calls.update(file_path=file_path, commands=commands) or {"success": True}
        ),
    )
    monkeypatch.setattr(
        builtin,
        "save_docx",
        lambda file_path: calls.update(saved_file_path=file_path) or {"success": True},
    )

    result = builtin.render_document_template(
        "test_template_with_sections",
        {
            "title": "测试报告",
            "sections": [
                {"title": "市场趋势", "body": "第一段数据分析。\n\n第二段影响分析。"},
                {"title": "行动建议", "body": "按优先级推进试点。"},
            ],
        },
    )

    assert result["section_count"] == 2
    assert calls["file_path"] == result["file_path"]
    assert calls["saved_file_path"] == result["file_path"]
    assert calls["commands"][0] == {
        "command": "set",
        "path": "/body/p[1]",
        "props": {
            "font.latin": "Times New Roman",
            "font.ea": "PingFang SC",
            "font.hint": "eastAsia",
        },
    }
    assert calls["commands"][9] == {
        "command": "add",
        "parent": "/body",
        "type": "paragraph",
        "props": {
            "text": "市场趋势",
            "style": "Heading1",
            "font.latin": "Times New Roman",
            "font.ea": "PingFang SC",
            "font.hint": "eastAsia",
            "pageBreakBefore": True,
        },
    }
    assert calls["commands"][10]["props"]["text"] == "第一段数据分析。"
    assert calls["commands"][11]["props"]["text"] == "第二段影响分析。"
    assert calls["commands"][13]["props"]["text"] == "按优先级推进试点。"


def test_officecli_merge_passes_data_as_the_required_flag(monkeypatch):
    from packages.tooling.officecli import pptx

    calls = {}
    monkeypatch.setattr(
        pptx,
        "run_officecli",
        lambda args: calls.update(args=args) or {"success": True},
    )

    pptx.merge_document("template.docx", "output.docx", {"title": "报告"})

    assert calls["args"][:4] == ["merge", "template.docx", "output.docx", "--data"]


def test_office_tool_resolves_a_packaged_template_id_to_its_file_path():
    expected = builtin._DOCUMENT_TEMPLATES["business_report_docx"]["path"]

    resolved = builtin._resolve_office_file_path("business_report_docx")

    assert resolved == str(expected)


def test_office_tool_adapter_passes_resolved_template_path_to_officecli():
    calls = {}

    def fake_view(file_path: str, mode: str = "outline"):
        calls.update(file_path=file_path, mode=mode)
        return {"success": True}

    adapted_view = builtin._with_resolved_office_file_path(fake_view)

    result = adapted_view(file_path="business_report_docx", mode="outline")

    assert result == {"success": True}
    assert calls["file_path"] == str(builtin._DOCUMENT_TEMPLATES["business_report_docx"]["path"])


def test_create_presentation_from_outline_creates_every_requested_slide(tmp_path, monkeypatch):
    batch_calls = {}
    monkeypatch.setattr(
        builtin,
        "render_document_template",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("PPT 不应使用静态模板")),
    )
    monkeypatch.setattr(
        builtin,
        "create_pptx",
        lambda _file_path: {"success": True},
    )
    monkeypatch.setattr(type(builtin.settings), "output_dir", property(lambda _self: tmp_path))
    monkeypatch.setattr(
        builtin,
        "batch_pptx",
        lambda file_path, commands: (
            batch_calls.update(file_path=file_path, commands=commands) or {"success": True}
        ),
    )
    monkeypatch.setattr(
        builtin,
        "view_pptx",
        lambda _path, mode: (
            {"data": {"totalSlides": 4}}
            if mode == "outline"
            else {"data": {"issues": []}}
            if mode == "issues"
            else {"data": {"slides": [{"texts": ["已完成"]}]}}
        ),
    )
    monkeypatch.setattr(builtin, "validate_pptx", lambda _path: {"success": True})

    result = builtin.create_presentation_from_outline(
        title="工业检测调研",
        subtitle="面向管理层的业务价值汇报",
        slides=[
            {"title": "背景", "body": "业务痛点", "key_message": "先建基线"},
            {"title": "价值", "body": "效率提升", "key_message": "先试点"},
            {"title": "行动", "body": "研究计划", "key_message": "分阶段推进"},
        ],
        filename="工业检测调研",
    )

    assert result["total_slides"] == 4
    assert result["file_path"] == str(tmp_path / "工业检测调研.pptx")
    assert len([item for item in batch_calls["commands"] if item["type"] == "slide"]) == 4
    backgrounds = [
        item["props"]["background"] for item in batch_calls["commands"] if item["type"] == "slide"
    ]
    assert backgrounds == ["0B1F33", "0B1F33", "FFFFFF", "0B1F33"]


def test_dynamic_presentation_uses_structured_layouts_without_static_template(monkeypatch):
    slides = [
        builtin._normalize_presentation_slide(
            {
                "title": "指标表现",
                "body": "试点验证了价值",
                "key_message": "先以数据验证价值",
                "metrics": [
                    {"value": "40%", "label": "复检工时下降"},
                    {"value": "2 周", "label": "试点交付周期"},
                    {"value": "3 条", "label": "优先产线"},
                ],
                "speaker_notes": "强调这是试点数据，不应外推为全量承诺。",
            }
        ),
        builtin._normalize_presentation_slide(
            {
                "title": "推进路径",
                "body": "完成基线、试点与扩展",
                "key_message": "两阶段降低落地风险",
                "steps": ["建立基线", "开展试点", "复盘并扩展"],
            }
        ),
    ]

    commands = builtin._build_presentation_deck_commands(
        title="工业检测",
        subtitle="试点汇报",
        date_text="2026.07",
        slides=slides,
        theme=builtin._PPT_THEMES["technology"],
    )

    shape_texts = [
        item["props"].get("text", "") for item in commands if item.get("type") == "shape"
    ]
    notes = [item for item in commands if item.get("type") == "notes"]
    assert any("40%" in text for text in shape_texts)
    assert any("复检工时下降" in text for text in shape_texts)
    assert len(notes) == 2
    assert "试点数据" in notes[0]["props"]["text"]
    assert all(item.get("type") != "from" for item in commands)


def test_dynamic_layouts_compact_long_text_without_repeating_timeline_steps():
    long_body = "。".join(["AI Agent 将多项业务操作串成可验证的自动化流程"] * 12)
    slides = [
        builtin._normalize_presentation_slide(
            {
                "title": "长正文",
                "body": long_body,
                "key_message": "先以可衡量的场景验证价值",
                "layout": "statement",
            }
        ),
        builtin._normalize_presentation_slide(
            {
                "title": "时间线",
                "body": "推进路径",
                "key_message": "逐步验证",
                "steps": ["建立基线", "启动试点", "复盘扩展"],
            }
        ),
        builtin._normalize_presentation_slide(
            {
                "title": "矩阵",
                "body": "落地条件",
                "key_message": "同步建设四项能力",
                "items": ["数据治理与质量控制" * 4] * 4,
            }
        ),
    ]

    commands = builtin._build_presentation_page_commands(slides)
    shape_texts = [
        item["props"].get("text", "") for item in commands if item.get("type") == "shape"
    ]
    text_shapes = [item for item in commands if item.get("type") == "shape"]

    assert any(0 < len(text) <= 125 for text in shape_texts if text.startswith("AI Agent"))
    assert shape_texts.count("复盘扩展") == 1
    assert any(
        shape["props"].get("text", "").startswith("数据治理")
        and shape["props"].get("height") == "2.6cm"
        for shape in text_shapes
    )


def test_section_layout_reserves_four_lines_for_its_evidence_summary():
    slide = builtin._normalize_presentation_slide(
        {
            "title": "行业全景概览",
            "body": "。".join(["AI正在从试验走向规模化落地"] * 6),
            "key_message": "效率、决策与体验是核心驱动力",
            "layout": "section",
        }
    )

    commands = builtin._build_presentation_slide_commands(slide, "section", 2)

    assert any(
        item["props"].get("height") == "3.2cm" and item["props"].get("size") == "20"
        for item in commands
        if item.get("type") == "shape"
    )


def test_create_presentation_rejects_an_unknown_theme():
    result = builtin.create_presentation_from_outline(
        title="测试",
        subtitle="测试",
        slides=[{"title": "一", "body": "A"}, {"title": "二", "body": "B"}],
        theme="unknown",
    )

    assert "未知 PPT 主题" in result["error"]


def test_presentation_layouts_break_up_three_identical_requests():
    commands = builtin._build_presentation_page_commands(
        [
            {"title": "一", "body": "A", "key_message": "结论", "layout": "kpi"},
            {"title": "二", "body": "B", "key_message": "结论", "layout": "kpi"},
            {"title": "三", "body": "C", "key_message": "结论", "layout": "kpi"},
        ]
    )

    slide_backgrounds = [
        item["props"]["background"] for item in commands if item["type"] == "slide"
    ]
    assert slide_backgrounds == ["FFFFFF", "FFFFFF", "FFFFFF"]
    assert any(item["props"].get("text") == "01" for item in commands if item["type"] == "shape")


def test_file_write_is_deferred_until_user_confirms(monkeypatch):
    from packages.agent_core import conversation
    from packages.agent_core.conversation import ConversationAgent

    agent = ConversationAgent.__new__(ConversationAgent)
    session = Session(title="测试", model="test-model")
    calls = []

    prompt = agent._request_file_write_confirmation(
        session,
        [
            ToolCallInfo(
                id="save-1",
                name="create_presentation_from_outline",
                arguments={"title": "测试汇报"},
            )
        ],
        0,
    )
    assert "确认" in prompt
    assert calls == []

    monkeypatch.setattr(
        conversation,
        "get_tool_func",
        lambda _name: lambda **_kwargs: calls.append("written") or {"file_path": "/tmp/test.pptx"},
    )
    reply, results = agent._complete_pending_file_write(session, "确认", 0)

    assert calls == ["written"]
    assert results[0][1]["file_path"] == "/tmp/test.pptx"
    assert "/tmp/test.pptx" in reply


def test_completed_chat_records_a_nonzero_response_duration():
    from types import SimpleNamespace

    from packages.agent_core.conversation import ConversationAgent

    agent = ConversationAgent.__new__(ConversationAgent)
    agent.model = "test-model"
    agent.client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(
                create=lambda **_kwargs: SimpleNamespace(
                    choices=[
                        SimpleNamespace(message=SimpleNamespace(content="已完成", tool_calls=None))
                    ]
                )
            )
        )
    )
    session = Session(title="测试", model="test-model")

    agent.chat(session, "你好")

    assert session.messages[-1].metadata["response_ms"] >= 1
