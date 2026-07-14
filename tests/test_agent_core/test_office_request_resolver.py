from packages.agent_core.office_request_resolver import OfficeRequestResolver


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
