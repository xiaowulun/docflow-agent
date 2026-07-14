"""Contract tests for the OfficeCLI PPT adapter.

Deck layouts are deliberately owned by the dynamic presentation generator in
``packages.agent_core.tools.builtin``.  These tests cover the stable L1/L2
adapter boundary rather than the removed, duplicate compose helpers.
"""

import json

from packages.tooling.officecli import pptx


def test_create_pptx_passes_the_target_path_to_officecli(monkeypatch):
    calls = []
    monkeypatch.setattr(pptx, "run_officecli", lambda args: calls.append(args) or {"success": True})

    result = pptx.create_pptx("deck.pptx")

    assert result["success"] is True
    assert calls == [["create", "deck.pptx"]]


def test_add_pptx_preserves_slide_properties(monkeypatch):
    calls = []
    monkeypatch.setattr(pptx, "run_officecli", lambda args: calls.append(args) or {"success": True})

    result = pptx.add_pptx(
        "deck.pptx",
        "/",
        "slide",
        {"title": "行业影响", "background": "0B1F33"},
    )

    assert result["success"] is True
    assert calls[0][:5] == ["add", "deck.pptx", "/", "--type", "slide"]
    assert "title=行业影响" in calls[0]
    assert "background=0B1F33" in calls[0]


def test_batch_pptx_sends_all_deck_commands_in_one_officecli_call(monkeypatch):
    calls = []
    monkeypatch.setattr(pptx, "run_officecli", lambda args: calls.append(args) or {"success": True})
    commands = [
        {"command": "add", "parent": "/", "type": "slide", "props": {"title": "封面"}},
        {"command": "add", "parent": "/slide[1]", "type": "shape", "props": {"text": "内容"}},
    ]

    result = pptx.batch_pptx("deck.pptx", commands)

    assert result["success"] is True
    assert calls[0][:3] == ["batch", "deck.pptx", "--commands"]
    assert json.loads(calls[0][3]) == commands


def test_set_pptx_forwards_properties_without_layout_side_effects(monkeypatch):
    calls = []
    monkeypatch.setattr(pptx, "run_officecli", lambda args: calls.append(args) or {"success": True})

    result = pptx.set_pptx("deck.pptx", "/slide[1]", {"background": "1A5276"})

    assert result["success"] is True
    assert calls == [["set", "deck.pptx", "/slide[1]", "--prop", "background=1A5276"]]
