"""Contract tests for the thin OfficeCLI Word adapter.

Document composition lives in ``render_document_template``.  The adapter must
only translate its structured operations into OfficeCLI arguments.
"""

from packages.tooling.officecli import docx


def test_create_docx_passes_the_target_path_to_officecli(monkeypatch):
    calls = []
    monkeypatch.setattr(docx, "run_officecli", lambda args: calls.append(args) or {"success": True})

    result = docx.create_docx("report.docx")

    assert result["success"] is True
    assert calls == [["create", "report.docx"]]


def test_add_docx_preserves_structured_properties(monkeypatch):
    calls = []
    monkeypatch.setattr(docx, "run_officecli", lambda args: calls.append(args) or {"success": True})

    result = docx.add_docx(
        "report.docx",
        "/body",
        "paragraph",
        {"text": "执行摘要", "style": "Heading1", "font.latin": "Times New Roman"},
    )

    assert result["success"] is True
    assert calls[0][:5] == ["add", "report.docx", "/body", "--type", "paragraph"]
    assert "text=执行摘要" in calls[0]
    assert "style=Heading1" in calls[0]
    assert "font.latin=Times New Roman" in calls[0]


def test_save_docx_flushes_the_resident_document(monkeypatch):
    calls = []
    monkeypatch.setattr(docx, "run_officecli", lambda args: calls.append(args) or {"success": True})

    result = docx.save_docx("report.docx")

    assert result["success"] is True
    assert calls == [["save", "report.docx"]]
