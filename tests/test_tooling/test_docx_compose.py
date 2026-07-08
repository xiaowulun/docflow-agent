from packages.tooling.officecli import docx


def test_compose_docx_report_generates_preview(monkeypatch):
    monkeypatch.setattr(docx.Path, "exists", lambda self: False)

    monkeypatch.setattr(docx, "create_docx", lambda file_path, force=False: {"success": True})
    monkeypatch.setattr(docx, "replace_docx", lambda file_path, new_content: {"success": True, "items": len(new_content)})
    monkeypatch.setattr(docx, "office_save", lambda file_path: {"success": True})
    monkeypatch.setattr(
        docx,
        "view_docx",
        lambda file_path, mode="outline": {"success": True, "data": {"headings": [{"text": "人工智能发展报告"}]}},
    )

    result = docx.compose_docx_report("人工智能发展.docx", "人工智能发展")

    assert result["success"] is True
    assert result["file_path"] == "人工智能发展.docx"
    assert result["sections"] >= 4
    assert result["preview"]["headings"][0]["text"] == "人工智能发展报告"


def test_compose_docx_report_accepts_custom_sections(monkeypatch):
    captured = {}

    monkeypatch.setattr(docx.Path, "exists", lambda self: False)
    monkeypatch.setattr(docx, "create_docx", lambda file_path, force=False: {"success": True})

    def fake_replace(file_path, new_content):
        captured["new_content"] = new_content
        return {"success": True}

    monkeypatch.setattr(docx, "replace_docx", fake_replace)
    monkeypatch.setattr(docx, "office_save", lambda file_path: {"success": True})
    monkeypatch.setattr(docx, "view_docx", lambda file_path, mode="outline": {"success": True, "data": {"headings": []}})

    result = docx.compose_docx_report(
        "report.docx",
        "人工智能发展研究报告",
        summary="基于公开资料整理",
        sections=[
            {"heading": "研究背景", "paragraphs": ["第一段", "第二段"]},
            {"heading": "核心发现", "paragraphs": ["第三段"]},
        ],
        references=[{"title": "资料一", "url": "https://example.com"}],
    )

    assert result["success"] is True
    headings = [item["props"]["text"] for item in captured["new_content"] if item["props"].get("style") == "Heading2"]
    assert headings == ["研究背景", "核心发现", "参考资料"]


def test_compose_docx_report_reuses_existing_file_when_overwriting(monkeypatch):
    called = {"create": 0, "close": 0, "replace": 0}

    monkeypatch.setattr(docx.Path, "exists", lambda self: True)
    monkeypatch.setattr(docx, "create_docx", lambda file_path, force=False: called.__setitem__("create", called["create"] + 1) or {"success": True})
    monkeypatch.setattr(docx, "run_officecli", lambda args: called.__setitem__("close", called["close"] + 1) or {"success": True})
    monkeypatch.setattr(docx, "replace_docx", lambda file_path, new_content: called.__setitem__("replace", called["replace"] + 1) or {"success": True})
    monkeypatch.setattr(docx, "office_save", lambda file_path: {"success": True})
    monkeypatch.setattr(docx, "view_docx", lambda file_path, mode="outline": {"success": True, "data": {}})

    result = docx.compose_docx_report("existing.docx", "人工智能发展", overwrite=True)

    assert result["success"] is True
    assert called["create"] == 0
    assert called["close"] == 1
    assert called["replace"] == 1
