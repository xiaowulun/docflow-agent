import zipfile

import pytest

from packages.tooling.officecli import pptx
from packages.tooling.officecli.wrapper import is_available


def test_create_pptx_supports_force(monkeypatch):
    calls = []

    def fake_run(args):
        calls.append(args)
        return {"success": True}

    monkeypatch.setattr(pptx, "run_officecli", fake_run)

    result = pptx.create_pptx("deck.pptx", force=True)

    assert result["success"] is True
    assert calls == [["close", "deck.pptx"], ["create", "deck.pptx", "--force"]]


def test_add_pptx_slide_with_layout_uses_query_results_count(monkeypatch):
    calls = []

    def fake_run(args):
        calls.append(args)
        if args[:3] == ["query", "deck.pptx", "slide"]:
            return {
                "success": True,
                "data": {"matches": 1, "results": [{"path": "/slide[1]"}]},
            }
        return {"success": True, "data": "ok"}

    monkeypatch.setattr(pptx, "run_officecli", fake_run)

    result = pptx.add_pptx_slide_with_layout(
        "deck.pptx",
        "第二页",
        [{"type": "shape", "props": {"text": "内容"}}],
        "title_content",
    )

    assert result["success"] is True
    assert result["slide_number"] == 2
    assert any(call[:4] == ["add", "deck.pptx", "/", "--type"] for call in calls)
    flattened_args = [arg for call_args in calls for arg in call_args]
    assert "title=第二页" in flattened_args
    assert "text=内容" in flattened_args


def test_add_pptx_slide_with_layout_strips_unsupported_style_prop(monkeypatch):
    calls = []

    def fake_run(args):
        calls.append(args)
        if args[:3] == ["query", "deck.pptx", "slide"]:
            return {"success": True, "data": {"matches": 0, "results": []}}
        return {"success": True, "data": "ok"}

    monkeypatch.setattr(pptx, "run_officecli", fake_run)

    result = pptx.add_pptx_slide_with_layout(
        "deck.pptx",
        "第一页",
        [{"type": "shape", "props": {"text": "内容", "style": "body"}}],
        "title_content",
    )

    assert result["success"] is True
    flattened_args = [arg for call_args in calls for arg in call_args]
    assert "style=body" not in flattened_args


def test_add_pptx_slide_with_layout_sets_title_placeholder(monkeypatch):
    calls = []

    def fake_run(args):
        calls.append(args)
        if args[:3] == ["query", "deck.pptx", "slide"]:
            return {"success": True, "data": {"matches": 0, "results": []}}
        return {"success": True, "data": "ok"}

    monkeypatch.setattr(pptx, "run_officecli", fake_run)

    result = pptx.add_pptx_slide_with_layout("deck.pptx", "封面标题", layout="title_only")

    assert result["success"] is True
    assert any(call[:3] == ["set", "deck.pptx", "/slide[1]/shape[1]"] for call in calls)


def test_clear_pptx_removes_slides_in_reverse_order(monkeypatch):
    captured = {}

    def fake_run(args):
        if args[:3] == ["query", "deck.pptx", "slide"]:
            return {
                "success": True,
                "data": {
                    "matches": 3,
                    "results": [
                        {"path": "/slide[1]"},
                        {"path": "/slide[2]"},
                        {"path": "/slide[3]"},
                    ],
                },
            }
        captured["args"] = args
        return {"success": True}

    monkeypatch.setattr(pptx, "run_officecli", fake_run)

    result = pptx.clear_pptx("deck.pptx")

    assert result["success"] is True
    assert '"/slide[3]"' in captured["args"][-1]
    assert captured["args"][-1].index('"/slide[3]"') < captured["args"][-1].index('"/slide[1]"')


def test_set_pptx_maps_slide_gradient_to_background(monkeypatch):
    captured = {}

    def fake_run(args):
        captured["args"] = args
        return {"success": True}

    monkeypatch.setattr(pptx, "run_officecli", fake_run)

    result = pptx.set_pptx(
        file_path="deck.pptx",
        path="/slide[1]",
        props={"gradient": "1a5276-2e86c1-180", "fill": "none"},
    )

    assert result["success"] is True
    assert "background=1a5276-2e86c1-180" in captured["args"]
    assert "gradient=1a5276-2e86c1-180" not in captured["args"]
    assert "fill=none" not in captured["args"]


def test_compose_pptx_presentation_generates_outline(monkeypatch):
    calls = {"slides": []}

    monkeypatch.setattr(pptx, "create_pptx", lambda file_path, force=False: {"success": True})
    monkeypatch.setattr(
        pptx,
        "add_pptx_slide_with_layout",
        lambda file_path, title, content=None, layout="title_content": calls["slides"].append(
            {"title": title, "layout": layout}
        ) or {"success": True, "slide_number": len(calls["slides"])},
    )
    monkeypatch.setattr(pptx, "set_pptx", lambda *args, **kwargs: {"success": True})
    monkeypatch.setattr(pptx, "add_pptx", lambda *args, **kwargs: {"success": True})
    monkeypatch.setattr(pptx, "office_save", lambda file_path: {"success": True})
    monkeypatch.setattr(pptx, "_count_persisted_slides", lambda file_path: len(calls["slides"]))
    monkeypatch.setattr(
        pptx,
        "view_pptx",
        lambda file_path, mode="outline": {
            "success": True,
            "data": {"totalSlides": len(calls["slides"])},
        },
    )

    result = pptx.compose_pptx_presentation("人工智能发展.pptx", "人工智能发展")

    assert result["success"] is True
    assert result["total_slides"] >= 6
    assert calls["slides"][0]["title"] == "人工智能发展"


def test_compose_pptx_presentation_accepts_custom_sections(monkeypatch):
    calls = {"slides": []}

    monkeypatch.setattr(pptx, "create_pptx", lambda file_path, force=False: {"success": True})
    monkeypatch.setattr(
        pptx,
        "add_pptx_slide_with_layout",
        lambda file_path, title, content=None, layout="title_content": calls["slides"].append(title)
        or {"success": True, "slide_number": len(calls["slides"])},
    )
    monkeypatch.setattr(pptx, "set_pptx", lambda *args, **kwargs: {"success": True})
    monkeypatch.setattr(pptx, "add_pptx", lambda *args, **kwargs: {"success": True})
    monkeypatch.setattr(pptx, "office_save", lambda file_path: {"success": True})
    monkeypatch.setattr(pptx, "_count_persisted_slides", lambda file_path: len(calls["slides"]))
    monkeypatch.setattr(
        pptx,
        "view_pptx",
        lambda file_path, mode="outline": {"success": True, "data": {"totalSlides": len(calls["slides"])}} ,
    )

    result = pptx.compose_pptx_presentation(
        "report.pptx",
        "人工智能发展研究报告",
        sections=[
            {"title": "研究背景", "body": "• 要点一\n• 要点二"},
            {"title": "核心发现", "body": "• 要点三\n• 要点四"},
        ],
        references=[{"title": "资料一", "url": "https://example.com"}],
        deck_mode="research_report",
    )

    assert result["success"] is True
    assert calls["slides"][0] == "人工智能发展研究报告"
    assert "研究目录" in calls["slides"]
    assert "参考资料" in calls["slides"]


def test_compose_pptx_presentation_uses_presentation_agenda_by_default(monkeypatch):
    calls = {"slides": []}

    monkeypatch.setattr(pptx, "create_pptx", lambda file_path, force=False: {"success": True})
    monkeypatch.setattr(
        pptx,
        "add_pptx_slide_with_layout",
        lambda file_path, title, content=None, layout="title_content": calls["slides"].append(title)
        or {"success": True, "slide_number": len(calls["slides"])},
    )
    monkeypatch.setattr(pptx, "set_pptx", lambda *args, **kwargs: {"success": True})
    monkeypatch.setattr(pptx, "add_pptx", lambda *args, **kwargs: {"success": True})
    monkeypatch.setattr(pptx, "office_save", lambda file_path: {"success": True})
    monkeypatch.setattr(pptx, "_count_persisted_slides", lambda file_path: len(calls["slides"]))
    monkeypatch.setattr(
        pptx,
        "view_pptx",
        lambda file_path, mode="outline": {"success": True, "data": {"totalSlides": len(calls["slides"])}} ,
    )

    result = pptx.compose_pptx_presentation(
        "deck.pptx",
        "AI 发展",
        sections=[{"title": "开场", "body": "• 要点一\n• 要点二"}],
    )

    assert result["success"] is True
    assert "内容提要" in calls["slides"]


def test_normalize_references_strips_markdown_and_urls():
    refs = pptx._normalize_references(
        [
            {
                "title": "OpenAI Blog",
                "url": "https://openai.com/index/computer-using-agent/",
                "note": "## What are **computer use models** https://example.com/very/long/link",
            }
        ]
    )

    assert refs == [
        {
            "title": "OpenAI Blog",
            "url": "https://openai.com/index/computer-using-agent/",
            "note": "What are computer use models",
        }
    ]


def test_compact_reference_url_returns_domain_label():
    compact = pptx._compact_reference_url(
        "https://www.smartcity.team/investment/industryanalysis/2025%E5%B9%B4%E4%BA%BA%E5%B7%A5%E6%99%BA%E8%83%BD%E6%A1%88%E4%BE%8B"
    )

    assert compact == "www.smartcity.team"


def test_build_reference_slides_splits_overflowing_references():
    slides = pptx._build_reference_slides(
        [
            {"title": f"资料{i}", "url": f"https://example.com/{i}", "note": "摘要"}
            for i in range(1, 6)
        ]
    )

    assert [slide["title"] for slide in slides] == ["参考资料", "参考资料（续 2/2）"]
    assert "来源域名：example.com" in slides[0]["body"]
    assert "来源域名：example.com" in slides[1]["body"]


def test_infer_section_layout_recognizes_dense_and_focus_slides():
    assert pptx._infer_section_layout("研究目录", "1. 背景\n2. 进展") == "agenda_cards"
    assert pptx._infer_section_layout("发展历程与三个阶段", "• 第一阶段\n• 第二阶段\n• 第三阶段") == "timeline_band"
    assert pptx._infer_section_layout("全球市场规模与投资格局", "• 融资金额占比超70%\n• 中国大模型占比36%\n• 接受度接近八成") == "chart_focus"
    assert pptx._infer_section_layout("关键进展", "• 一\n• 二\n• 三\n• 四\n• 五\n• 六") == "two_column"
    assert (
        pptx._infer_section_layout(
            "核心结论",
            "• 这是一条非常长的重点结论，用来占据更大的视觉重心\n• 支撑点一\n• 支撑点二\n• 支撑点三\n• 支撑点四",
        )
        == "spotlight"
    )


def test_extract_chart_metrics_supports_percent_and_magnitude_values():
    metrics = pptx._extract_chart_metrics(
        [
            "全球AI日活跃用户突破3000万",
            "AI软硬件市场将以40%至55%的年增长率持续增长",
            "市场规模有望达到7800亿美元",
        ]
    )

    assert len(metrics) == 3
    assert metrics[0]["value"] == 3000
    assert metrics[1]["unit"] == "%"
    assert metrics[2]["unit"] == "亿美元"
    assert (
        pptx._infer_section_layout(
            "核心结论",
            "• 这是一条非常长的重点结论，用来占据更大的视觉重心\n• 支撑点一\n• 支撑点二",
        )
        == "title_content"
    )


@pytest.mark.skipif(not is_available(), reason="officecli not installed")
def test_compose_pptx_presentation_persists_real_slides(tmp_path):
    file_path = tmp_path / "real_deck.pptx"

    result = pptx.compose_pptx_presentation(
        str(file_path),
        "人工智能发展",
        sections=[
            {"title": "研究背景", "body": "• 要点一\n• 要点二\n• 要点三"},
            {"title": "核心进展", "body": "• 要点四\n• 要点五\n• 要点六"},
        ],
        references=[{"title": "示例来源", "url": "https://example.com", "note": "验证来源页"}],
    )

    assert result["success"] is True
    reopened = pptx.view_pptx(str(file_path), mode="outline")
    assert reopened["success"] is True
    assert reopened["data"]["totalSlides"] == result["total_slides"]

    with zipfile.ZipFile(file_path) as archive:
        slide_parts = [
            name for name in archive.namelist()
            if name.startswith("ppt/slides/slide") and name.endswith(".xml")
        ]
    assert len(slide_parts) == result["total_slides"]
