from packages.agent_core.router import route_request
from packages.schemas.task import RuntimeMode


def test_route_request_defaults_to_chat():
    runtime_mode = route_request("什么是 RAG？")

    assert runtime_mode == RuntimeMode.CHAT


def test_route_request_keeps_read_only_research_in_chat():
    runtime_mode = route_request("帮我收集一下 AI Agent 领域的资料，先不要做文档")

    assert runtime_mode == RuntimeMode.CHAT


def test_route_request_defaults_to_research_then_document_for_content_ppt():
    runtime_mode = route_request("帮我做一个关于人工智能发展史的演讲 PPT")

    assert runtime_mode == RuntimeMode.DOCUMENT


def test_route_request_prefers_document_from_context_when_files_exist():
    runtime_mode = route_request(
        "把我上传的方案整理成客户提案 PPT",
        has_files=True,
    )

    assert runtime_mode == RuntimeMode.DOCUMENT
