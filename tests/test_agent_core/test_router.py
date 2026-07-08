from packages.agent_core.router import route_request
from packages.schemas.task import ExecutionPath, RuntimeMode


def test_route_request_defaults_to_chat_only():
    runtime_mode, execution_path = route_request("什么是 RAG？")

    assert runtime_mode == RuntimeMode.CHAT
    assert execution_path == ExecutionPath.CHAT_ONLY


def test_route_request_can_classify_research_only():
    runtime_mode, execution_path = route_request("帮我收集一下 AI Agent 领域的资料，先不要做文档")

    assert runtime_mode == RuntimeMode.RESEARCH
    assert execution_path == ExecutionPath.RESEARCH_ONLY


def test_route_request_defaults_to_research_then_document_for_content_ppt():
    runtime_mode, execution_path = route_request("帮我做一个关于人工智能发展史的演讲 PPT")

    assert runtime_mode == RuntimeMode.DOCUMENT
    assert execution_path == ExecutionPath.RESEARCH_THEN_DOCUMENT


def test_route_request_prefers_document_from_context_when_files_exist():
    runtime_mode, execution_path = route_request(
        "把我上传的方案整理成客户提案 PPT",
        has_files=True,
    )

    assert runtime_mode == RuntimeMode.DOCUMENT
    assert execution_path == ExecutionPath.DOCUMENT_FROM_CONTEXT
