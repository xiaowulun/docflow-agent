import sys
from types import SimpleNamespace

from packages.agent_core.tools import builtin


def test_filter_search_results_prefers_authoritative_sources():
    results = [
        {
            "title": "AI狐報's post",
            "url": "https://www.facebook.com/example",
            "content": "Skip to content Log in Sign up",
            "raw_content": "欢迎在文末留言讨论",
            "score": 0.9,
        },
        {
            "title": "logo openvela. 登录社区云. 零基础必看",
            "url": "https://example.com/tutorial",
            "content": "qq_34419312 3505人浏览 2025-05-16 09:00:00",
            "raw_content": "面向开发人员的 API 与 SDK",
            "score": 0.8,
        },
        {
            "title": "Computer use for automating operations",
            "url": "https://www.anthropic.com/news/computer-use",
            "content": (
                "Claude can use computers by looking at a screen, moving a cursor, "
                "clicking and typing."
            ),
            "raw_content": "Official announcement about computer use capabilities.",
            "score": 0.6,
        },
    ]

    filtered = builtin._filter_search_results("computer use", results, limit=2)

    assert len(filtered) == 1
    assert filtered[0]["url"] == "https://www.anthropic.com/news/computer-use"


def test_filter_search_results_deduplicates_tracking_urls_and_identical_content():
    results = [
        {
            "title": "官方市场报告",
            "url": "https://example.com/report?utm_source=search",
            "snippet": "该报告包含市场规模、统计口径和风险边界，可作为研究素材。",
        },
        {
            "title": "官方市场报告",
            "url": "https://example.com/report#overview",
            "snippet": "该报告包含市场规模、统计口径和风险边界，可作为研究素材。",
        },
    ]

    filtered = builtin._filter_search_results("市场报告", results)

    assert filtered == [results[0]]


def test_web_search_ignores_broken_proxy_environment(monkeypatch):
    captured = {}

    class FakeTavilyClient:
        def __init__(self, *, api_key, session):
            captured["api_key"] = api_key
            captured["session"] = session

        def search(self, **_kwargs):
            return {"results": []}

    monkeypatch.setattr(builtin.settings, "tavily_api_key", "test-key")
    monkeypatch.setitem(sys.modules, "tavily", SimpleNamespace(TavilyClient=FakeTavilyClient))

    result = builtin.web_search("A股市场")

    assert result["count"] == 0
    assert captured["session"].trust_env is False
