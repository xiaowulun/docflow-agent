"""M0 capability restrictions for formats outside the document write spine."""

from packages.agent_core.tools.builtin import (
    _merge_document_with_resolved_template,
    get_tool_func,
    get_tool_schemas,
)


def test_xlsx_write_tools_are_not_exposed_or_callable_during_m0():
    exposed_names = {schema["function"]["name"] for schema in get_tool_schemas()}

    assert not {"create_xlsx", "set_xlsx", "add_xlsx", "remove_xlsx", "batch_xlsx"} & exposed_names
    assert get_tool_func("create_xlsx") is None
    assert get_tool_func("set_xlsx") is None


def test_xlsx_read_tools_remain_available_during_m0():
    exposed_names = {schema["function"]["name"] for schema in get_tool_schemas()}

    assert {"view_xlsx", "get_xlsx", "query_xlsx", "validate_xlsx"} <= exposed_names
    assert get_tool_func("view_xlsx") is not None


def test_generic_office_merge_rejects_xlsx_and_pdf_outputs():
    result = _merge_document_with_resolved_template("template.xlsx", "report.xlsx", {})

    assert result["error"] == "M0 期间仅允许生成 docx 或 pptx，xlsx/pdf 写入已禁用"
