from packages.agent_core.content_context_resolver import ContentContextResolver
from packages.agent_core.office_request_resolver import OfficeRequestResolver
from packages.schemas.conversation import Session


class _Owner:
    _DIRECT_DOCUMENT_KINDS = ("ppt", "docx")

    @staticmethod
    def _clean_research_topic(value: str) -> str:
        return value.strip()

    @staticmethod
    def _is_research_request(_value: str) -> bool:
        return False


def test_extract_docx_topic_does_not_compile_an_invalid_file_reference_pattern():
    resolver = OfficeRequestResolver(_Owner())

    topic = resolver.extract_direct_docx_topic("生成一份关于工业视觉检测趋势的 Word 文档")

    assert topic == "工业视觉检测趋势"


def test_extract_docx_topic_strips_copula_before_a_quoted_report_title():
    resolver = OfficeRequestResolver(_Owner())

    topic = resolver.extract_direct_docx_topic(
        "帮我做一份报告 这个报告是“工业检测缺陷类型以及检测方法”"
    )

    assert topic == "工业检测缺陷类型以及检测方法"


def test_extract_ppt_topic_from_a_request_that_explicitly_names_the_topic():
    resolver = OfficeRequestResolver(_Owner())

    topic = resolver.extract_direct_ppt_topic(
        "我想要你帮我生成一份ppt 主题是 openai与anthropic的相爱相杀"
    )

    assert topic == "openai与anthropic的相爱相杀"


def test_extract_ppt_topic_excludes_delivery_brief_after_the_document_kind():
    resolver = OfficeRequestResolver(_Owner())

    topic = resolver.extract_direct_ppt_topic(
        "帮我做一份关于A股市场市场分析的ppt。默认范围：2025全年与2026年截至目前，"
        "面向投资者，12页，需要数据支撑。"
    )

    assert topic == "A股市场市场分析"


def test_optional_intent_classifier_uses_a_short_no_retry_client():
    calls = []

    class _Completions:
        def create(self, **_kwargs):
            message = type("Message", (), {"content": "{}"})()
            choice = type("Choice", (), {"message": message})()
            return type(
                "Response",
                (),
                {"choices": [choice]},
            )()

    class _Client:
        def __init__(self):
            self.chat = type("Chat", (), {"completions": _Completions()})()

        def with_options(self, **kwargs):
            calls.append(kwargs)
            return self

    class _ModelOwner(_Owner):
        client = _Client()
        model = "test-model"

        @staticmethod
        def _completion_options(**_kwargs):
            return {}

    resolver = OfficeRequestResolver(_ModelOwner())

    assert resolver._infer_intent_with_llm("返回 JSON") == "{}"
    assert calls == [{"timeout": 8, "max_retries": 0}]


def test_explicit_ppt_request_selects_only_the_ppt_document_path():
    calls = []

    class RoutingOwner(_Owner):
        def _prepare_office_task_payload(self, _session, _user_input, doc_kind):
            calls.append(doc_kind)
            return {"topic": "openai与anthropic的相爱相杀"} if doc_kind == "ppt" else None

    resolver = OfficeRequestResolver(RoutingOwner())
    doc_kind, payload = resolver.resolve_direct_document_request(
        Session(),
        "我想要你帮我生成一份ppt 主题是 openai与anthropic的相爱相杀",
    )

    assert doc_kind == "ppt"
    assert payload == {"topic": "openai与anthropic的相爱相杀"}
    assert calls == ["ppt"]


def test_existing_content_is_bound_before_extracting_a_new_docx_topic():
    class RoutingOwner(_Owner):
        def _resolve_content_binding(self, _session, _user_input):
            return {
                "decision": "reuse_current",
                "content_id": "report_1",
                "title": "当前A股市场分析报告",
            }

        def _prepare_bound_content_task_payload(self, _session, _user_input, doc_kind, binding):
            assert doc_kind == "docx"
            assert binding["content_id"] == "report_1"
            return {"topic": binding["title"], "content_binding": binding}

    resolver = OfficeRequestResolver(RoutingOwner())
    session = Session(active_content_id="report_1", active_content_title="当前A股市场分析报告")

    doc_kind, payload = resolver.resolve_direct_document_request(
        session,
        "不用那么多，一半就行，弄好了给我整理成 Word 文档",
    )

    assert doc_kind == "docx"
    assert payload == {
        "topic": "当前A股市场分析报告",
        "content_binding": {
            "decision": "reuse_current",
            "content_id": "report_1",
            "title": "当前A股市场分析报告",
        },
    }


def test_context_role_can_use_llm_to_accept_an_explicit_replacement_topic():
    resolver = ContentContextResolver(lambda _prompt: '{"decision":"create_new"}')

    decision = resolver.resolve(
        user_input="做一份 Word，主题是新能源汽车出海",
        active_content_id="report_1",
        candidates=[{"id": "report_1", "title": "当前A股市场分析报告"}],
    )

    assert decision == {"decision": "create_new"}
