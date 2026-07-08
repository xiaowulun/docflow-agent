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
            "content": "Claude can use computers by looking at a screen, moving a cursor, clicking and typing.",
            "raw_content": "Official announcement about computer use capabilities.",
            "score": 0.6,
        },
    ]

    filtered = builtin._filter_search_results("computer use", results, limit=2)

    assert len(filtered) == 1
    assert filtered[0]["url"] == "https://www.anthropic.com/news/computer-use"
