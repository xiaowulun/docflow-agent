import subprocess

from packages.tooling.officecli import wrapper


def test_run_officecli_accepts_success_json_even_when_exit_code_nonzero(monkeypatch):
    monkeypatch.setattr(wrapper, "find_binary", lambda: "officecli")

    def fake_run(*args, **kwargs):
        return subprocess.CompletedProcess(
            args=["officecli"],
            returncode=2,
            stdout='{"success": true, "data": "ok", "warnings": [{"code": "warning"}]}',
            stderr="",
        )

    monkeypatch.setattr(wrapper.subprocess, "run", fake_run)

    result = wrapper.run_officecli(["add", "deck.pptx", "/slide[1]", "--type", "shape"])

    assert result["success"] is True
    assert result["data"] == "ok"


def test_run_officecli_raises_for_nonzero_exit_with_failed_json(monkeypatch):
    monkeypatch.setattr(wrapper, "find_binary", lambda: "officecli")

    def fake_run(*args, **kwargs):
        return subprocess.CompletedProcess(
            args=["officecli"],
            returncode=2,
            stdout='{"success": false, "error": {"code": "bad"}}',
            stderr="",
        )

    monkeypatch.setattr(wrapper.subprocess, "run", fake_run)

    try:
        wrapper.run_officecli(["add", "deck.pptx", "/slide[1]", "--type", "shape"])
    except wrapper.OfficeCLIError as exc:
        assert '"success": false' in str(exc)
    else:
        raise AssertionError("expected OfficeCLIError")
