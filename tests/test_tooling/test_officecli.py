"""
OfficeCLI 工具集成测试。

需要本地已安装 officecli 二进制，否则这些测试会被跳过。
"""

import os
import tempfile

import pytest

from packages.tooling import ToolRegistry
from packages.tooling.officecli import is_available

pytestmark = pytest.mark.skipif(
    not is_available(),
    reason="officecli 未安装",
)


class TestOfficeCLIBase:
    """验证底层封装可用。"""

    def test_is_available(self):
        assert is_available()

    def test_create_docx(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "test.docx")
            result = ToolRegistry.call("create_docx", path=path)
            assert result.get("success") is True
            assert os.path.exists(path)


class TestWordFlow:
    """Word 创建 -> 写入 -> 查看 完整流程。"""

    def test_create_and_edit_docx(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "report.docx")

            # 创建
            r = ToolRegistry.call("create_docx", path=path)
            assert r.get("success") is True

            # 添加标题
            r = ToolRegistry.call(
                "add_docx",
                file_path=path,
                parent="/body",
                element_type="paragraph",
                props={"text": "Q4 业务报告", "style": "Heading1"},
            )
            assert r.get("success") is True

            # 添加正文
            r = ToolRegistry.call(
                "add_docx",
                file_path=path,
                parent="/body",
                element_type="paragraph",
                props={"text": "本季度营收增长 25%。"},
            )
            assert r.get("success") is True

            # 查看大纲
            outline = ToolRegistry.call("view_docx", file_path=path, mode="outline")
            assert outline.get("success") is True
            headings = outline["data"].get("headings", [])
            assert any("Q4 业务报告" in h.get("text", "") for h in headings)

            # 获取元素
            get_result = ToolRegistry.call("get_docx", file_path=path, path="/body/p[1]")
            assert get_result.get("success") is True


class TestExcelFlow:
    """Excel 创建 -> 写入 -> 查看 完整流程。"""

    def test_create_and_edit_xlsx(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "data.xlsx")

            r = ToolRegistry.call("create_xlsx", path=path)
            assert r.get("success") is True

            r = ToolRegistry.call(
                "set_xlsx",
                file_path=path,
                path="/Sheet1/A1",
                props={"value": "Name", "bold": "true"},
            )
            assert r.get("success") is True

            r = ToolRegistry.call(
                "set_xlsx",
                file_path=path,
                path="/Sheet1/A2",
                props={"value": "Alice"},
            )
            assert r.get("success") is True

            text = ToolRegistry.call("view_xlsx", file_path=path, mode="text")
            assert text.get("success") is True
            assert "Alice" in str(text["data"])


class TestPPTFlow:
    """PPT 创建 -> 写入 -> 查看 完整流程。"""

    def test_create_and_edit_pptx(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "deck.pptx")

            r = ToolRegistry.call("create_pptx", path=path)
            assert r.get("success") is True

            r = ToolRegistry.call(
                "add_pptx",
                file_path=path,
                parent="/",
                element_type="slide",
                props={"title": "Hello OfficeCLI"},
            )
            assert r.get("success") is True

            r = ToolRegistry.call(
                "add_pptx",
                file_path=path,
                parent="/slide[1]",
                element_type="shape",
                props={
                    "text": "营收增长 25%",
                    "x": "2cm",
                    "y": "5cm",
                    "font": "Arial",
                    "size": "24",
                },
            )
            assert r.get("success") is True

            outline = ToolRegistry.call("view_pptx", file_path=path, mode="outline")
            assert outline.get("success") is True
            assert "Hello OfficeCLI" in str(outline["data"])


class TestHelp:
    """帮助工具可用。"""

    def test_office_help(self):
        result = ToolRegistry.call("office_help", fmt="docx", element="paragraph")
        assert "stdout" in result
        assert "paragraph" in result["stdout"].lower()
