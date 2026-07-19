"""
pi agent 内置工具集

第一版聚焦会话内草稿管理与显式保存。
生成和编辑先写入草稿，只有在用户确认后才调用保存工具落盘。
"""

import re
from contextvars import ContextVar, Token
from datetime import date
from functools import wraps
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import requests

from apps.api.app.services.document_store import get_document_store
from config import settings
from packages.schemas.document import Document
from packages.tooling.officecli.docx import (  # noqa: F401
    add_docx,
    batch_docx,
    create_docx,
    get_docx,
    move_docx,
    query_docx,
    remove_docx,
    save_docx,
    set_docx,
    swap_docx,
    validate_docx,
    view_docx,
)
from packages.tooling.officecli.pptx import (  # noqa: F401
    add_pptx,
    batch_pptx,
    create_pptx,
    get_pptx,
    merge_document,
    move_pptx,
    office_help,
    query_pptx,
    remove_pptx,
    set_pptx,
    swap_pptx,
    validate_pptx,
    view_pptx,
)
from packages.tooling.officecli.schemas import OFFICECLI_SCHEMAS
from packages.tooling.officecli.xlsx import (  # noqa: F401
    add_xlsx,
    batch_xlsx,
    create_xlsx,
    get_xlsx,
    import_xlsx,
    move_xlsx,
    query_xlsx,
    remove_xlsx,
    set_xlsx,
    swap_xlsx,
    validate_xlsx,
    view_xlsx,
)

_CURRENT_SESSION_ID: ContextVar[str | None] = ContextVar("current_session_id", default=None)

_TEMPLATE_DIR = Path(__file__).resolve().parents[3] / "templates" / "office"
_DOCX_LATIN_FONT = "Times New Roman"
_DOCX_CJK_FONT = "PingFang SC"
_DOCUMENT_TEMPLATES = {
    "business_report_docx": {
        "title": "商务研究报告（Word）",
        "description": "适用于研究报告、项目方案和管理简报；含封面、结论页和页码。",
        "path": _TEMPLATE_DIR / "business_report.docx",
        "fields": [
            "title",
            "subtitle",
            "summary",
            "key_findings",
            "next_steps",
            "date",
            "prepared_for",
        ],
    },
}

_PPT_THEMES = {
    "corporate": {
        "name": "商务蓝",
        "description": "深蓝+金色，适合管理汇报、商务方案",
        "dark_bg": "0B1F33",
        "light_bg": "FFFFFF",
        "ink": "0B1F33",
        "light_ink": "FFFFFF",
        "accent": "F2D13D",
        "muted": "B8C7D9",
        "subtle": "52677D",
        "card_bg": "EEF2F6",
    },
    "technology": {
        "name": "科技紫",
        "description": "深紫+青色，适合技术方案、产品介绍",
        "dark_bg": "1A1035",
        "light_bg": "FFFFFF",
        "ink": "1A1035",
        "light_ink": "FFFFFF",
        "accent": "6C5CE7",
        "muted": "A29BFE",
        "subtle": "636E72",
        "card_bg": "F0EDFF",
    },
    "creative": {
        "name": "活力橙",
        "description": "深灰+橙色，适合营销方案、创意提案",
        "dark_bg": "2D3436",
        "light_bg": "FFFFFF",
        "ink": "2D3436",
        "light_ink": "FFFFFF",
        "accent": "E17055",
        "muted": "FAB1A0",
        "subtle": "636E72",
        "card_bg": "FFF0EB",
    },
    "academic": {
        "name": "学术绿",
        "description": "深绿+浅绿，适合研究报告、学术汇报",
        "dark_bg": "1B4332",
        "light_bg": "FFFFFF",
        "ink": "1B4332",
        "light_ink": "FFFFFF",
        "accent": "40916C",
        "muted": "95D5B2",
        "subtle": "52796F",
        "card_bg": "EDF5F0",
    },
    "minimal": {
        "name": "极简灰",
        "description": "黑白灰，适合内部汇报、简洁风格",
        "dark_bg": "212529",
        "light_bg": "FFFFFF",
        "ink": "212529",
        "light_ink": "FFFFFF",
        "accent": "868E96",
        "muted": "CED4DA",
        "subtle": "868E96",
        "card_bg": "F8F9FA",
    },
}

_PRESENTATION_LAYOUTS = (
    "section",
    "statement",
    "three_forces",
    "comparison",
    "timeline",
    "chart",
    "kpi",
    "matrix",
    "system",
    "image_hero",
    "closing",
)


def _resolve_office_file_path(file_path: str) -> str:
    """Resolve a packaged template ID before handing a path to OfficeCLI.

    Template catalog entries use stable logical IDs (for example,
    ``business_report_docx``), while OfficeCLI expects an actual filesystem path.
    The adapter keeps low-level Office tools safe when an agent uses an ID from
    ``list_document_templates`` by mistake.
    """
    normalized = str(file_path or "").strip()
    template = _DOCUMENT_TEMPLATES.get(normalized)
    if template is not None:
        return str(template["path"])
    return normalized


def _with_resolved_office_file_path(tool_func):
    """Adapt OfficeCLI read/write tools to accept a packaged template ID."""

    @wraps(tool_func)
    def wrapped(*args, **kwargs):
        if args:
            return tool_func(_resolve_office_file_path(args[0]), *args[1:], **kwargs)
        if "file_path" in kwargs:
            return tool_func(
                file_path=_resolve_office_file_path(kwargs["file_path"]),
                **{key: value for key, value in kwargs.items() if key != "file_path"},
            )
        return tool_func(*args, **kwargs)

    return wrapped


def _merge_document_with_resolved_template(
    template_path: str,
    output_path: str,
    data: dict,
) -> dict:
    """Expose OfficeCLI merge while allowing a catalog template ID as input."""
    if Path(output_path).suffix.lower() in {".xlsx", ".pdf"}:
        return {"error": "M0 期间仅允许生成 docx 或 pptx，xlsx/pdf 写入已禁用"}
    return merge_document(_resolve_office_file_path(template_path), output_path, data)


list_contents_schema = {
    "type": "function",
    "function": {
        "name": "list_contents",
        "description": (
            "列出当前会话里的所有草稿和已保存内容。当用户提到刚才那份、已有内容或内容列表时使用。"
        ),
        "parameters": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
}


read_content_schema = {
    "type": "function",
    "function": {
        "name": "read_content",
        "description": "读取一份已有内容的完整正文和元信息。当需要查看、引用或修改已有内容时使用。",
        "parameters": {
            "type": "object",
            "properties": {
                "content_id": {
                    "type": "string",
                    "description": "要读取的内容 ID",
                }
            },
            "required": ["content_id"],
        },
    },
}


write_content_schema = {
    "type": "function",
    "function": {
        "name": "write_content",
        "description": (
            "把一份新生成的正文写入当前会话草稿。生成新内容后先调用它保存草稿，但不要自动保存成文件。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "title": {
                    "type": "string",
                    "description": "内容标题",
                },
                "content": {
                    "type": "string",
                    "description": "完整正文内容",
                },
                "content_type": {
                    "type": "string",
                    "description": "内容类型，例如 text、note、summary、draft",
                },
            },
            "required": ["title", "content"],
        },
    },
}


edit_content_schema = {
    "type": "function",
    "function": {
        "name": "edit_content",
        "description": (
            "更新一份已有草稿的完整正文。当用户要求润色、扩写、改写或重写已有内容时使用。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "content_id": {
                    "type": "string",
                    "description": "要更新的内容 ID",
                },
                "content": {
                    "type": "string",
                    "description": "更新后的完整正文",
                },
                "title": {
                    "type": "string",
                    "description": "可选，更新后的标题",
                },
            },
            "required": ["content_id", "content"],
        },
    },
}


save_content_schema = {
    "type": "function",
    "function": {
        "name": "save_content",
        "description": (
            "把一份已有草稿保存为文件。"
            "用户明确要求生成文件（例如 Word/.docx）或确认保存时调用；"
            "未指定格式时默认使用 md。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "content_id": {
                    "type": "string",
                    "description": "要保存的内容 ID",
                },
                "format": {
                    "type": "string",
                    "description": "保存格式，支持 md、txt 或 docx；未指定时默认 md",
                },
                "filename": {
                    "type": "string",
                    "description": "可选，自定义文件名，不需要带扩展名",
                },
            },
            "required": ["content_id"],
        },
    },
}


export_revised_content_as_docx_schema = {
    "type": "function",
    "function": {
        "name": "export_revised_content_as_docx",
        "description": "将已确认的草稿修订版本导出为新的 Word 文件，不覆盖原草稿。",
        "parameters": {
            "type": "object",
            "properties": {
                "source_content_id": {"type": "string", "description": "来源草稿 ID"},
                "content": {"type": "string", "description": "已确认的完整修订正文"},
                "title": {"type": "string", "description": "Word 标题"},
                "filename": {"type": "string", "description": "输出文件名，不含扩展名"},
                "charts": {
                    "type": "array",
                    "description": "已审核的数据图表规格；只允许来自修订计划的数值。",
                },
            },
            "required": ["source_content_id", "content", "title"],
        },
    },
}


list_document_templates_schema = {
    "type": "function",
    "function": {
        "name": "list_document_templates",
        "description": (
            "列出可直接用 OfficeCLI 填充的项目内置 Word 模板。PPT 使用动态版式引擎生成。"
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}


render_document_template_schema = {
    "type": "function",
    "function": {
        "name": "render_document_template",
        "description": (
            "用项目内置模板生成 Word 文件，并通过 OfficeCLI 用数据填充占位符。"
            "用户明确需要 docx 时优先使用；PPT 请使用 "
            "create_presentation_from_outline；文件会保存到 create_files。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "template_id": {
                    "type": "string",
                    "description": "模板 ID，先用 list_document_templates 查询。",
                },
                "data": {
                    "type": "object",
                    "description": "填充模板占位符的数据，例如 title、subtitle、summary。",
                },
                "filename": {
                    "type": "string",
                    "description": "可选文件名，不需要扩展名。",
                },
            },
            "required": ["template_id", "data"],
        },
    },
}


create_presentation_from_outline_schema = {
    "type": "function",
    "function": {
        "name": "create_presentation_from_outline",
        "description": (
            "根据完整内容大纲动态生成多页、可编辑的 PowerPoint。所有页面均由 OfficeCLI 原生创建，"
            "会自动生成封面、选择多样版式、写入演讲者备注并校验结构与版式问题。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "PPT 主标题"},
                "subtitle": {"type": "string", "description": "PPT 副标题或汇报说明"},
                "slides": {
                    "type": "array",
                    "description": (
                        "封面之外的内容页。优先用 items、metrics、comparison、steps 等结构化字段，"
                        "不要把全部内容塞进 body。长演示必须混用多个 layout，连续三页不得同版式。"
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "body": {"type": "string"},
                            "key_message": {"type": "string"},
                            "layout": {
                                "type": "string",
                                "enum": list(_PRESENTATION_LAYOUTS),
                                "description": "页面版式；不填时系统会按叙事节奏自动选择。",
                            },
                            "items": {
                                "type": "array",
                                "description": (
                                    "要点、卡片或矩阵单元；每项可为字符串，"
                                    "或含 label/detail 的对象。"
                                ),
                                "items": {},
                            },
                            "metrics": {
                                "type": "array",
                                "description": "KPI 项；每项可含 value、label、detail。",
                                "items": {"type": "object"},
                            },
                            "chart": {
                                "type": "object",
                                "description": (
                                    "仅当已有可比数值时使用。包含 title、series_name、categories"
                                    "（字符串数组）和 values（数字数组）。"
                                ),
                            },
                            "comparison": {
                                "type": "object",
                                "description": (
                                    "对比页内容，含 left_label、right_label、left、right。"
                                ),
                            },
                            "steps": {
                                "type": "array",
                                "description": "时间线或流程步骤；每项可含 label 与 detail。",
                                "items": {},
                            },
                            "image_path": {
                                "type": "string",
                                "description": "可选的本地图片绝对路径，仅 image_hero 使用。",
                            },
                            "speaker_notes": {
                                "type": "string",
                                "description": (
                                    "可选演讲者备注；不填时系统依据页面结论生成简短备注。"
                                ),
                            },
                        },
                        "required": ["title", "body"],
                    },
                },
                "filename": {"type": "string", "description": "可选输出文件名，不带扩展名"},
                "date_text": {"type": "string", "description": "可选封面日期或版本信息"},
                "theme": {
                    "type": "string",
                    "enum": list(_PPT_THEMES),
                    "description": (
                        "PPT 主题：corporate、technology、creative、academic 或 minimal。"
                    ),
                },
            },
            "required": ["title", "subtitle", "slides"],
        },
    },
}


def set_current_session_id(session_id: str) -> Token:
    """设置当前工具调用的会话上下文"""
    return _CURRENT_SESSION_ID.set(session_id)


def reset_current_session_id(token: Token) -> None:
    """重置当前工具调用的会话上下文"""
    _CURRENT_SESSION_ID.reset(token)


def _require_session_id() -> str:
    session_id = _CURRENT_SESSION_ID.get()
    if not session_id:
        raise RuntimeError("当前工具调用缺少会话上下文")
    return session_id


def list_contents() -> dict:
    """列出当前会话下的所有内容对象"""
    session_id = _require_session_id()
    store = get_document_store()
    documents = store.list_by_session(session_id)
    return {
        "count": len(documents),
        "contents": [_serialize_content_summary(doc) for doc in documents],
    }


def read_content(content_id: str) -> dict:
    """读取指定内容对象"""
    content = _get_session_content(content_id)
    if content is None:
        return {"error": f"内容不存在: {content_id}"}

    return _serialize_content_detail(content)


def write_content(
    title: str,
    content: str,
    content_type: str = "text",
) -> dict:
    """创建新的会话草稿"""
    session_id = _require_session_id()
    store = get_document_store()
    document = Document(
        session_id=session_id,
        title=title.strip() or "未命名内容",
        content=content,
        content_type=content_type or "text",
    )
    store.create(document)
    detail = _serialize_content_detail(document)
    detail["message"] = "草稿已写入"
    return detail


def edit_content(
    content_id: str,
    content: str,
    title: str | None = None,
) -> dict:
    """更新已有草稿"""
    existing = _get_session_content(content_id)
    if existing is None:
        return {"error": f"内容不存在: {content_id}"}

    store = get_document_store()
    updated = store.update(content_id, content=content, title=title)
    if updated is None:
        return {"error": f"内容更新失败: {content_id}"}

    detail = _serialize_content_detail(updated)
    detail["message"] = "草稿已更新"
    return detail


def save_content(
    content_id: str,
    format: str = "md",
    filename: str | None = None,
) -> dict:
    """将草稿保存成文件"""
    content = _get_session_content(content_id)
    if content is None:
        return {"error": f"内容不存在: {content_id}"}

    fmt = (format or "md").lower().strip()
    if fmt not in {"md", "txt", "docx"}:
        return {"error": f"暂不支持的保存格式: {fmt}"}

    output_dir = settings.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    safe_name = _safe_filename(filename or content.title or "untitled")
    output_path = _next_available_path(output_dir, safe_name, fmt)
    if fmt == "docx":
        _write_docx(output_path, content.title, content.content)
    else:
        output_path.write_text(content.content, encoding="utf-8")

    store = get_document_store()
    updated = store.mark_saved(
        content_id,
        output_format=fmt,
        file_path=str(output_path),
    )
    if updated is None:
        return {"error": f"保存状态更新失败: {content_id}"}

    return {
        "id": updated.id,
        "title": updated.title,
        "format": fmt,
        "file_path": updated.file_path,
        "message": f"内容已保存为 {fmt} 文件",
    }


def export_revised_content_as_docx(
    source_content_id: str,
    content: str,
    title: str,
    filename: str | None = None,
    charts: list[dict] | None = None,
) -> dict:
    """Write a confirmed revision as a new artifact, preserving the source draft."""
    source = _get_session_content(source_content_id)
    if source is None:
        return {"error": f"内容不存在: {source_content_id}"}
    revised_content = str(content or "").strip()
    if not revised_content:
        return {"error": "修订后的正文为空，已停止导出"}

    output_dir = settings.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    safe_title = str(title or source.title).strip() or source.title
    output_path = _next_available_path(output_dir, _safe_filename(filename or safe_title), "docx")
    try:
        _write_docx(output_path, safe_title, revised_content)
        chart_count = _append_docx_charts(output_path, list(charts or []))
    except Exception as exc:
        return {"error": f"Word 导出失败: {exc}"}
    if not output_path.is_file() or output_path.stat().st_size == 0:
        return {"error": "Word 导出后文件为空"}

    document = Document(
        session_id=_require_session_id(),
        title=safe_title,
        content=revised_content,
        content_type="revised_document",
        output_format="docx",
        is_saved=True,
        file_path=str(output_path),
    )
    get_document_store().create(document)
    return {
        "content_id": document.id,
        "source_content_id": source.id,
        "title": document.title,
        "format": "docx",
        "file_path": document.file_path,
        "chart_count": chart_count,
        "message": "已将确认后的修订版本导出为 Word",
    }


def _append_docx_charts(output_path: Path, charts: list[dict]) -> int:
    """Embed only planner-provided, source-grounded chart data into a Word artifact."""
    if not charts:
        return 0
    text_view = view_docx(str(output_path), "text")
    elements = (text_view.get("data") or {}).get("elements") or []
    paths_by_text = {
        str(element.get("text") or "").strip(): str(element.get("path") or "")
        for element in elements
        if isinstance(element, dict)
    }
    inserted = 0
    for chart in charts:
        heading_path = paths_by_text.get(str(chart.get("after_heading") or "").strip())
        categories = chart.get("categories") or []
        values = chart.get("values") or []
        if not heading_path or len(categories) != len(values) or len(categories) < 2:
            raise ValueError(f"图表缺少可定位章节或有效数据：{chart.get('title') or '未命名图表'}")
        add_docx(
            str(output_path),
            heading_path,
            "chart",
            {
                "chartType": "column",
                "title": str(chart.get("title") or "数据对比"),
                "categories": ",".join(str(item) for item in categories),
                "data": (
                    f"{str(chart.get('series_name') or '数值')}:"
                    + ",".join(str(item) for item in values)
                ),
                "dataLabels": "value",
                "width": "15cm",
                "height": "8cm",
                "colors": "2E74B5",
            },
        )
        inserted += 1
    save_result = save_docx(str(output_path))
    if not save_result.get("success", False):
        raise ValueError(save_result.get("error") or "图表未能保存")
    return inserted


def list_document_templates() -> dict:
    """Return first-party OfficeCLI templates available to the assistant."""
    templates = []
    for template_id, template in _DOCUMENT_TEMPLATES.items():
        path = template["path"]
        templates.append(
            {
                "id": template_id,
                "title": template["title"],
                "description": template["description"],
                "format": path.suffix.lstrip("."),
                "fields": template["fields"],
                "available": path.exists(),
            }
        )
    return {"count": len(templates), "templates": templates}


def render_document_template(
    template_id: str,
    data: dict,
    filename: str | None = None,
) -> dict:
    """Merge data into a first-party Office template and save it under create_files."""
    template = _DOCUMENT_TEMPLATES.get(template_id)
    if template is None:
        return {"error": f"未知模板: {template_id}"}

    template_path = template["path"]
    if not template_path.exists():
        return {"error": f"模板文件不存在: {template_path}"}

    output_dir = settings.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    suffix = template_path.suffix.lstrip(".")
    output_path = _next_available_path(
        output_dir,
        _safe_filename(filename or str(data.get("title") or template["title"])),
        suffix,
    )

    try:
        merge_result = merge_document(str(template_path), str(output_path), dict(data))
    except Exception as exc:
        return {"error": f"OfficeCLI 模板填充失败: {exc}"}
    if not merge_result.get("success", False):
        return {"error": f"OfficeCLI 模板填充失败: {merge_result.get('error', merge_result)}"}

    section_commands, section_count = _build_docx_section_commands(data.get("sections"))
    try:
        outline_result = view_docx(str(output_path), "outline")
    except Exception as exc:
        return {"error": f"OfficeCLI 文档检查失败: {exc}"}
    if not outline_result.get("success", False):
        return {"error": f"OfficeCLI 文档检查失败: {outline_result.get('error', outline_result)}"}
    existing_paragraphs = (outline_result.get("data") or {}).get("paragraphs")
    font_commands = _build_docx_font_normalization_commands(existing_paragraphs)
    commands = font_commands + section_commands
    if commands:
        try:
            append_result = batch_docx(str(output_path), commands)
        except Exception as exc:
            return {"error": f"OfficeCLI 报告正文写入失败: {exc}"}
        if not append_result.get("success", False):
            detail = append_result.get("error", append_result)
            return {"error": f"OfficeCLI 报告正文写入失败: {detail}"}
        try:
            save_result = save_docx(str(output_path))
        except Exception as exc:
            return {"error": f"OfficeCLI 文档落盘失败: {exc}"}
        if not save_result.get("success", False):
            detail = save_result.get("error", save_result)
            return {"error": f"OfficeCLI 文档落盘失败: {detail}"}

    result = {
        "template_id": template_id,
        "title": str(data.get("title") or template["title"]),
        "format": suffix,
        "file_path": str(output_path),
        "message": "已使用内置模板生成文件",
        "officecli_result": merge_result,
        "section_count": section_count,
    }
    session_id = _CURRENT_SESSION_ID.get()
    if session_id:
        document = get_document_store().upsert_file_document(
            session_id=session_id,
            title=result["title"],
            content=_template_content_summary(data),
            content_type="generated_file",
            output_format=suffix,
            file_path=str(output_path),
        )
        result["content_id"] = document.id
    return result


def create_presentation_from_outline(
    title: str,
    subtitle: str,
    slides: list[dict],
    filename: str | None = None,
    date_text: str | None = None,
    theme: str = "corporate",
) -> dict:
    """Create a fully dynamic, native PPTX through OfficeCLI only."""
    normalized_slides = [
        _normalize_presentation_slide(item) for item in slides if isinstance(item, dict)
    ]
    if len(normalized_slides) < 2:
        return {"error": "至少需要 2 页内容大纲；系统会额外生成 1 页封面。"}
    if len(normalized_slides) > 30:
        return {"error": "单次最多生成 30 页内容大纲，请拆分为多份演示文稿。"}
    if theme not in _PPT_THEMES:
        return {"error": f"未知 PPT 主题: {theme}。可选主题：{'、'.join(_PPT_THEMES)}"}

    selected_theme = _PPT_THEMES[theme]
    clean_title = _sanitize_presentation_text(title) or "未命名演示文稿"
    clean_subtitle = _sanitize_presentation_text(subtitle)
    output_dir = settings.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = _next_available_path(
        output_dir,
        _safe_filename(filename or clean_title),
        "pptx",
    )
    file_path = str(output_path)

    try:
        create_result = create_pptx(file_path)
    except Exception as exc:
        return {"error": f"OfficeCLI 创建 PowerPoint 失败: {exc}"}
    if not create_result.get("success", True):
        return {"error": "OfficeCLI 未能创建 PowerPoint 文件。"}

    commands = _build_presentation_deck_commands(
        title=clean_title,
        subtitle=clean_subtitle,
        date_text=_sanitize_presentation_text(date_text or date.today().isoformat()),
        slides=normalized_slides,
        theme=selected_theme,
    )
    try:
        batch_result = batch_pptx(file_path, commands)
    except Exception as exc:
        return {"error": f"OfficeCLI 写入动态 PPT 页面失败: {exc}", "file_path": file_path}
    if not batch_result.get("success", True):
        return {"error": "OfficeCLI 未能完成全部动态 PPT 页面。", "file_path": file_path}

    expected_slide_count = len(normalized_slides) + 1
    try:
        outline = view_pptx(file_path, "outline")
        actual_slide_count = int((outline.get("data") or {}).get("totalSlides", 0))
        text_view = view_pptx(file_path, "text")
        issues_view = view_pptx(file_path, "issues")
        validation = validate_pptx(file_path)
    except Exception as exc:
        return {"error": f"PPT 生成后的校验失败: {exc}", "file_path": file_path}

    if actual_slide_count != expected_slide_count:
        return {
            "error": (
                f"PPT 页数校验失败：期望 {expected_slide_count} 页，实际 {actual_slide_count} 页。"
            ),
            "file_path": file_path,
        }
    if _presentation_text_has_placeholder(text_view):
        return {"error": "PPT 中仍有未替换的模板占位符。", "file_path": file_path}
    if not validation.get("success", False):
        return {"error": "PPT 文件结构校验失败。", "file_path": file_path}
    layout_issues = _presentation_layout_issues(issues_view)
    if layout_issues:
        return {
            "error": f"PPT 版式校验发现需要修复的问题：{'；'.join(layout_issues)}",
            "file_path": file_path,
            "layout_issues": layout_issues,
        }

    content_id = None
    session_id = _CURRENT_SESSION_ID.get()
    if session_id:
        document = get_document_store().upsert_file_document(
            session_id=session_id,
            title=clean_title,
            content=_presentation_content_summary(normalized_slides),
            content_type="generated_presentation",
            output_format="pptx",
            file_path=file_path,
        )
        content_id = document.id

    return {
        "title": clean_title,
        "format": "pptx",
        "file_path": file_path,
        "content_id": content_id,
        "total_slides": actual_slide_count,
        "theme": theme,
        "message": "已通过 OfficeCLI 动态生成并校验多页 PowerPoint",
    }


def _normalize_presentation_slide(slide: dict) -> dict[str, object]:
    body = _sanitize_presentation_text(slide.get("body", ""))
    return {
        "title": _sanitize_presentation_text(slide.get("title", "")) or "未命名页面",
        "body": body or "请补充该页内容。",
        "key_message": _sanitize_presentation_text(slide.get("key_message", ""))
        or _presentation_compact_text(body, 48)
        or "请结合资料范围解读本页内容。",
        "layout": _sanitize_presentation_text(slide.get("layout", "")).lower(),
        "items": _normalize_presentation_items(slide.get("items")),
        "metrics": _normalize_presentation_metrics(slide.get("metrics")),
        "chart": _normalize_presentation_chart(slide.get("chart")),
        "steps": _normalize_presentation_items(slide.get("steps")),
        "comparison": _normalize_presentation_comparison(slide.get("comparison")),
        "image_path": _sanitize_presentation_text(slide.get("image_path", "")),
        "speaker_notes": _sanitize_presentation_text(slide.get("speaker_notes", "")),
        "source": _sanitize_presentation_text(slide.get("source", "")),
    }


def _normalize_presentation_items(value: object) -> list[dict[str, str]]:
    if not isinstance(value, list):
        return []
    items: list[dict[str, str]] = []
    for raw_item in value:
        if isinstance(raw_item, str):
            text = _sanitize_presentation_text(raw_item)
            if text:
                items.append({"label": text, "detail": ""})
        elif isinstance(raw_item, dict):
            label = _sanitize_presentation_text(
                raw_item.get("label") or raw_item.get("value") or raw_item.get("title") or ""
            )
            detail = _sanitize_presentation_text(
                raw_item.get("detail") or raw_item.get("description") or ""
            )
            if label or detail:
                items.append({"label": label or detail, "detail": detail})
    return items[:8]


def _normalize_presentation_metrics(value: object) -> list[dict[str, str]]:
    """Keep a KPI's big value and its explanatory label as distinct fields."""
    if not isinstance(value, list):
        return []
    metrics: list[dict[str, str]] = []
    for raw_metric in value:
        if isinstance(raw_metric, str):
            value_text = _sanitize_presentation_text(raw_metric)
            if value_text:
                metrics.append({"label": value_text, "detail": "关键指标"})
        elif isinstance(raw_metric, dict):
            value_text = _sanitize_presentation_text(
                raw_metric.get("value") or raw_metric.get("title") or raw_metric.get("label") or ""
            )
            detail = _sanitize_presentation_text(
                raw_metric.get("label")
                or raw_metric.get("detail")
                or raw_metric.get("description")
                or ""
            )
            if value_text or detail:
                metrics.append({"label": value_text or detail, "detail": detail or "关键指标"})
    return metrics[:6]


def _normalize_presentation_chart(value: object) -> dict[str, object]:
    raw = value if isinstance(value, dict) else {}
    categories = raw.get("categories")
    values = raw.get("values")
    if (
        not isinstance(categories, list)
        or not isinstance(values, list)
        or not 2 <= len(categories) <= 8
        or len(categories) != len(values)
        or not all(isinstance(item, str) and item.strip() for item in categories)
        or not all(isinstance(item, (int, float)) for item in values)
    ):
        return {}
    return {
        "title": _sanitize_presentation_text(raw.get("title") or "数据对比"),
        "series_name": _sanitize_presentation_text(raw.get("series_name") or "数值"),
        "categories": [item.strip() for item in categories],
        "values": values,
    }


def _normalize_presentation_comparison(value: object) -> dict[str, str]:
    raw = value if isinstance(value, dict) else {}
    return {
        "left_label": _sanitize_presentation_text(raw.get("left_label") or "现状"),
        "right_label": _sanitize_presentation_text(raw.get("right_label") or "目标"),
        "left": _sanitize_presentation_text(raw.get("left") or ""),
        "right": _sanitize_presentation_text(raw.get("right") or ""),
    }


def _sanitize_presentation_text(text: object) -> str:
    cleaned = _sanitize_docx_text(str(text or ""))
    cleaned = re.sub(r"^#{1,6}\s+", "", cleaned, flags=re.MULTILINE)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def _presentation_text_has_placeholder(value: object) -> bool:
    if isinstance(value, str):
        return "{{" in value or "}}" in value
    if isinstance(value, dict):
        return any(_presentation_text_has_placeholder(item) for item in value.values())
    if isinstance(value, list):
        return any(_presentation_text_has_placeholder(item) for item in value)
    return False


def _template_content_summary(data: dict) -> str:
    """Keep a short searchable record for a generated Office artifact."""
    values = [str(value).strip() for value in data.values() if str(value).strip()]
    return "\n".join(values)[:4000]


def _clean_docx_section_text(value: object) -> str:
    """Turn generated section text into plain Word paragraph text."""
    text = str(value or "").strip()
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    return text


def _build_docx_section_commands(sections: object) -> tuple[list[dict], int]:
    """Build the dynamic report body appended after the template's summary page."""
    if not isinstance(sections, list):
        return [], 0

    commands: list[dict] = []
    section_count = 0
    for item in sections:
        if not isinstance(item, dict):
            continue
        title = _clean_docx_section_text(item.get("title"))
        body = _clean_docx_section_text(item.get("body"))
        if not title or not body:
            continue

        commands.append(
            {
                "command": "add",
                "parent": "/body",
                "type": "paragraph",
                "props": {
                    "text": title,
                    "style": "Heading1",
                    "font.latin": _DOCX_LATIN_FONT,
                    "font.ea": _DOCX_CJK_FONT,
                    "font.hint": "eastAsia",
                    # The supplied template is the executive-summary page. The
                    # detailed body intentionally starts on a new page.
                    "pageBreakBefore": section_count == 0,
                },
            }
        )
        for paragraph in re.split(r"\n\s*\n+", body):
            paragraph = paragraph.strip()
            if paragraph:
                commands.append(
                    {
                        "command": "add",
                        "parent": "/body",
                        "type": "paragraph",
                        "props": {
                            "text": paragraph,
                            "style": "Normal",
                            "font.latin": _DOCX_LATIN_FONT,
                            "font.ea": _DOCX_CJK_FONT,
                            "font.hint": "eastAsia",
                            "spaceAfter": "8pt",
                        },
                    }
                )
        section_count += 1
    return commands, section_count


def _build_docx_font_normalization_commands(paragraph_count: object) -> list[dict]:
    """Apply the project's CJK/Latin font policy to template paragraphs."""
    if not isinstance(paragraph_count, int) or paragraph_count < 1:
        return []
    return [
        {
            "command": "set",
            "path": f"/body/p[{index}]",
            "props": {
                "font.latin": _DOCX_LATIN_FONT,
                "font.ea": _DOCX_CJK_FONT,
                "font.hint": "eastAsia",
            },
        }
        for index in range(1, paragraph_count + 1)
    ]


def _build_presentation_deck_commands(
    *,
    title: str,
    subtitle: str,
    date_text: str,
    slides: list[dict[str, object]],
    theme: dict,
) -> list[dict]:
    """Create the cover plus every dynamic content page in one OfficeCLI batch."""
    return _build_presentation_cover_commands(
        title, subtitle, date_text, theme
    ) + _build_presentation_page_commands(
        slides,
        theme,
    )


def _build_presentation_cover_commands(
    title: str,
    subtitle: str,
    date_text: str,
    theme: dict,
) -> list[dict]:
    return [
        {
            "command": "add",
            "parent": "/",
            "type": "slide",
            "props": {"layout": "blank", "background": theme["dark_bg"]},
        },
        _ppt_rect("1.5cm", "1.5cm", "0.35cm", "15.8cm", theme["accent"]),
        _ppt_shape(
            "DOCFLOW  /  PRESENTATION",
            "2.7cm",
            "3cm",
            "24cm",
            "0.8cm",
            size="14",
            bold=True,
            color=theme["muted"],
        ),
        _ppt_shape(
            title,
            "2.7cm",
            "5.1cm",
            "27cm",
            "4.3cm",
            size="46",
            bold=True,
            color=theme["light_ink"],
        ),
        _ppt_shape(
            subtitle or "面向决策与行动的结构化汇报",
            "2.7cm",
            "10.8cm",
            "25cm",
            "1.5cm",
            size="22",
            color=theme["muted"],
        ),
        _ppt_shape(
            date_text,
            "2.7cm",
            "15.2cm",
            "12cm",
            "0.8cm",
            size="14",
            color=theme["muted"],
        ),
    ]


def _build_presentation_page_commands(
    slides: list[dict[str, object]],
    theme: dict | None = None,
) -> list[dict]:
    """Build a varied Swiss-style page rhythm rather than cloning one body slide."""
    commands: list[dict] = []
    selected_layouts: list[str] = []
    for index, slide in enumerate(slides):
        layout = _select_presentation_layout(slide, index, len(slides))
        if len(selected_layouts) >= 2 and selected_layouts[-1] == selected_layouts[-2] == layout:
            layout = _next_presentation_layout(layout)
        selected_layouts.append(layout)
        commands.extend(_build_presentation_slide_commands(slide, layout, index + 2, theme))
    return commands


def _select_presentation_layout(slide: dict[str, object], index: int, total: int) -> str:
    requested = str(slide.get("layout") or "")
    if requested in _PRESENTATION_LAYOUTS:
        if requested != "image_hero" or _presentation_image_path(slide):
            return requested
    if slide.get("metrics"):
        return "kpi"
    if slide.get("chart"):
        return "chart"
    comparison = slide.get("comparison") or {}
    if isinstance(comparison, dict) and (comparison.get("left") or comparison.get("right")):
        return "comparison"
    if slide.get("steps"):
        return "timeline"
    if _presentation_image_path(slide):
        return "image_hero"
    items = slide.get("items") or []
    if len(items) >= 4:
        return "matrix"
    if len(items) == 3:
        return "three_forces"
    if index == total - 1:
        return "closing"
    defaults = ("statement", "three_forces", "comparison", "timeline", "matrix", "system")
    return defaults[index % len(defaults)]


def _next_presentation_layout(layout: str) -> str:
    index = _PRESENTATION_LAYOUTS.index(layout)
    return _PRESENTATION_LAYOUTS[(index + 1) % len(_PRESENTATION_LAYOUTS)]


def _build_presentation_slide_commands(
    slide: dict[str, object], layout: str, page_number: int, theme: dict | None = None
) -> list[dict]:
    """Translate Guizang-inspired Swiss layout families into editable PPT shapes."""
    t = theme or _PPT_THEMES["corporate"]
    dark = layout in {"section", "statement", "closing"}
    background = t["dark_bg"] if dark else t["light_bg"]
    ink = t["light_ink"] if dark else t["ink"]
    commands = [
        {
            "command": "add",
            "parent": "/",
            "type": "slide",
            "props": {"layout": "blank", "background": background},
        },
        _ppt_shape(
            str(slide["title"]),
            "1.5cm",
            "0.85cm",
            "29cm",
            "3cm",
            size="38",
            bold=True,
            color=ink,
        ),
        _ppt_shape(
            f"{page_number:02d}",
            "31cm",
            "1.35cm",
            "2cm",
            "0.8cm",
            size="13",
            bold=True,
            color=t["accent"],
            align="right",
        ),
    ]
    if layout == "section":
        commands += [
            _ppt_shape(
                str(slide["key_message"]),
                "1.5cm",
                "6.2cm",
                "23cm",
                "3.6cm",
                size="40",
                color=t["light_ink"],
                bold=True,
            ),
            _ppt_shape(
                _presentation_compact_text(str(slide["body"]), 95),
                "1.5cm",
                "11.2cm",
                "19cm",
                "3.2cm",
                size="20",
                color=t["muted"],
            ),
            _ppt_rect("25cm", "6.2cm", "7.5cm", "7.5cm", t["accent"]),
        ]
    elif layout == "statement":
        commands += [
            _ppt_shape(
                _presentation_compact_text(str(slide["key_message"]), 58),
                "1.5cm",
                "5cm",
                "22cm",
                "6.8cm",
                size="39",
                color=t["light_ink"],
                bold=True,
            ),
            _ppt_shape(
                _presentation_compact_text(str(slide["body"]), 125),
                "24.5cm",
                "5.2cm",
                "8.3cm",
                "8cm",
                size="18",
                color=t["muted"],
            ),
            _ppt_rect("1.5cm", "14cm", "10cm", "1.5cm", t["accent"]),
        ]
    elif layout == "three_forces":
        points = _presentation_slot_items(slide, "items", 3, max_chars=48)
        for index, point in enumerate(points):
            x = f"{1.5 + index * 10.6:.1f}cm"
            commands += [
                _ppt_rect(x, "5cm", "9.4cm", "8cm", t["card_bg"]),
                _ppt_shape(
                    f"0{index + 1}",
                    x,
                    "5.6cm",
                    "8cm",
                    "0.8cm",
                    size="16",
                    bold=True,
                    color=t["accent"],
                ),
                _ppt_shape(point, x, "7cm", "8.1cm", "4.8cm", size="20", color=t["ink"], bold=True),
            ]
        commands.append(
            _ppt_shape(
                _presentation_compact_text(str(slide["key_message"]), 36),
                "1.5cm",
                "14.5cm",
                "31cm",
                "1cm",
                size="18",
                color=t["subtle"],
            )
        )
    elif layout == "comparison":
        comparison = slide["comparison"] if isinstance(slide.get("comparison"), dict) else {}
        left, right = _presentation_points(str(slide["body"]), 2)
        left = str(comparison.get("left") or left)
        right = str(comparison.get("right") or right)
        commands += [
            _ppt_shape(
                str(comparison.get("left_label") or "现状"),
                "1.5cm",
                "4.7cm",
                "14cm",
                "1.1cm",
                size="18",
                bold=True,
                color=t["subtle"],
            ),
            _ppt_shape(
                str(comparison.get("right_label") or "目标"),
                "18cm",
                "4.7cm",
                "14cm",
                "1.1cm",
                size="18",
                bold=True,
                color=t["accent"],
            ),
            _ppt_rect("16.5cm", "4.7cm", "0.08cm", "10.4cm", t["accent"]),
            _ppt_shape(
                left, "1.5cm", "6cm", "13.8cm", "7.8cm", size="25", color=t["ink"], bold=True
            ),
            _ppt_shape(
                right, "18cm", "6cm", "13.8cm", "7.8cm", size="25", color=t["ink"], bold=True
            ),
            _ppt_shape(
                _presentation_compact_text(str(slide["key_message"]), 64),
                "1.5cm",
                "15.2cm",
                "30cm",
                "1.6cm",
                size="18",
                color=t["subtle"],
            ),
        ]
    elif layout == "timeline":
        points = _presentation_slot_items(slide, "steps", 4, max_chars=30, pad=False)
        timeline_step = 24.0 / max(len(points) - 1, 1)
        commands.append(_ppt_rect("2.2cm", "9cm", "29cm", "0.12cm", t["accent"]))
        for index, point in enumerate(points):
            x = 2.0 + index * timeline_step
            commands += [
                _ppt_rect(f"{x - 0.25:.1f}cm", "8.3cm", "1.4cm", "1.4cm", t["accent"]),
                _ppt_shape(
                    f"0{index + 1}",
                    f"{x - 0.25:.1f}cm",
                    "8.5cm",
                    "1.4cm",
                    "1.0cm",
                    size="10",
                    bold=True,
                    color=t["dark_bg"],
                    align="center",
                ),
                _ppt_shape(
                    point,
                    f"{x - 0.5:.1f}cm",
                    "5.5cm",
                    "7cm",
                    "3cm",
                    size="18",
                    color=t["ink"],
                    bold=True,
                ),
            ]
        commands.append(
            _ppt_shape(
                _presentation_compact_text(str(slide["key_message"]), 90),
                "1.5cm",
                "14.5cm",
                "31cm",
                "1.8cm",
                size="19",
                color=t["subtle"],
            )
        )
    elif layout == "kpi":
        metrics = _presentation_slot_items(slide, "metrics", 3)
        commands += [
            _ppt_shape(
                _presentation_compact_text(str(slide["key_message"]), 72),
                "1.5cm",
                "4.6cm",
                "29cm",
                "2cm",
                size="22",
                color=t["subtle"],
            )
        ]
        for index, metric in enumerate(metrics):
            x = f"{1.5 + index * 10.55:.2f}cm"
            commands += [
                _ppt_rect(x, "7cm", "9.75cm", "6.7cm", t["dark_bg"]),
                _ppt_shape(
                    _presentation_metric_value(slide, index),
                    x,
                    "8.1cm",
                    "9.75cm",
                    "2.3cm",
                    size="42",
                    color=t["light_ink"],
                    bold=True,
                    align="center",
                ),
                _ppt_shape(
                    _presentation_metric_detail(slide, index),
                    x,
                    "11.2cm",
                    "9.75cm",
                    "1.2cm",
                    size="18",
                    color=t["muted"],
                    align="center",
                ),
            ]
    elif layout == "chart":
        chart = slide.get("chart") if isinstance(slide.get("chart"), dict) else {}
        commands += [
            {
                "command": "add",
                "parent": "/slide[last()]",
                "type": "chart",
                "props": {
                    "chartType": "column",
                    "title": str(chart.get("title") or "数据对比"),
                    "series1.name": str(chart.get("series_name") or "数值"),
                    "series1.values": ",".join(str(item) for item in chart.get("values") or []),
                    "series1.color": t["accent"],
                    "categories": ",".join(str(item) for item in chart.get("categories") or []),
                    "x": "1.5cm",
                    "y": "4.5cm",
                    "width": "20cm",
                    "height": "10.5cm",
                },
            },
            _ppt_rect("22.5cm", "4.5cm", "9.7cm", "10.5cm", t["card_bg"]),
            _ppt_shape(
                _presentation_compact_text(str(slide["key_message"]), 42),
                "23.1cm",
                "5.2cm",
                "8.5cm",
                "2.5cm",
                size="22",
                color=t["ink"],
                bold=True,
            ),
            _ppt_shape(
                _presentation_compact_text(str(slide["body"]), 150),
                "23.1cm",
                "8.2cm",
                "8.4cm",
                "5.5cm",
                size="17",
                color=t["subtle"],
            ),
        ]
    elif layout == "matrix":
        points = _presentation_slot_items(slide, "items", 4, max_chars=50)
        for index, point in enumerate(points):
            col, row = index % 2, index // 2
            x, y = 1.5 + col * 15.9, 4.8 + row * 5.2
            commands += [
                _ppt_rect(f"{x:.1f}cm", f"{y:.1f}cm", "14.7cm", "4.2cm", t["card_bg"]),
                _ppt_shape(
                    f"0{index + 1}",
                    f"{x + 0.7:.1f}cm",
                    f"{y + 0.4:.1f}cm",
                    "1.2cm",
                    "0.8cm",
                    size="13",
                    bold=True,
                    color=t["accent"],
                ),
                _ppt_shape(
                    point,
                    f"{x + 0.7:.1f}cm",
                    f"{y + 1.4:.1f}cm",
                    "13.1cm",
                    "2.6cm",
                    size="20",
                    bold=True,
                    color=t["ink"],
                ),
            ]
        commands.append(
            _ppt_shape(
                _presentation_compact_text(str(slide["key_message"]), 48),
                "1.5cm",
                "16cm",
                "31cm",
                "0.8cm",
                size="16",
                color=t["subtle"],
            )
        )
    elif layout == "system":
        points = _presentation_slot_items(slide, "items", 3, max_chars=38)
        for index, point in enumerate(points):
            y = 4.8 + index * 3.2
            commands += [
                _ppt_rect("4.5cm", f"{y:.1f}cm", "24.5cm", "2.8cm", t["card_bg"]),
                _ppt_rect("4.5cm", f"{y:.1f}cm", "0.45cm", "2.8cm", t["accent"]),
                _ppt_shape(
                    point,
                    "5.7cm",
                    f"{y + 0.45:.1f}cm",
                    "21cm",
                    "1.9cm",
                    size="22",
                    color=t["ink"],
                    bold=True,
                ),
            ]
    elif layout == "image_hero":
        image_path = _presentation_image_path(slide)
        if image_path:
            commands += [
                _ppt_picture(image_path, "1.5cm", "4.5cm", "31cm", "8.2cm"),
                _ppt_rect("1.5cm", "13.7cm", "31cm", "2.1cm", t["dark_bg"]),
                _ppt_shape(
                    str(slide["key_message"]),
                    "2cm",
                    "14.15cm",
                    "29.8cm",
                    "1.1cm",
                    size="20",
                    color=t["light_ink"],
                    bold=True,
                ),
            ]
        else:
            return _build_presentation_slide_commands(slide, "statement", page_number, theme)
    else:  # closing
        commands += [
            _ppt_shape(
                str(slide["key_message"]),
                "1.5cm",
                "5.2cm",
                "23cm",
                "5.8cm",
                size="42",
                color=t["light_ink"],
                bold=True,
            ),
            _ppt_shape(
                _presentation_compact_text(str(slide["body"]), 100),
                "1.5cm",
                "12.4cm",
                "20cm",
                "3.7cm",
                size="19",
                color=t["muted"],
            ),
            _ppt_rect("24.5cm", "5.2cm", "8.2cm", "8.2cm", t["accent"]),
            _ppt_shape(
                "下一步",
                "25.3cm",
                "6.2cm",
                "6.5cm",
                "1cm",
                size="18",
                bold=True,
                color=t["dark_bg"],
                align="center",
            ),
            _ppt_shape(
                "从试点开始\n形成闭环",
                "25.3cm",
                "8cm",
                "6.5cm",
                "3cm",
                size="23",
                bold=True,
                color=t["dark_bg"],
                align="center",
                valign="middle",
            ),
        ]
    commands.append(_ppt_notes(_presentation_speaker_notes(slide)))
    source = _presentation_source_footer(str(slide.get("source") or ""))
    if source:
        commands.append(
            _ppt_shape(
                source,
                "1.5cm",
                "17.55cm",
                "28cm",
                "0.65cm",
                size="9",
                color=t["subtle"],
            )
        )
    return commands


def _presentation_points(text: str, count: int) -> list[str]:
    pieces = [item.strip(" •-\t") for item in re.split(r"\n+|[；;。]", text) if item.strip(" •-\t")]
    if not pieces:
        pieces = ["围绕关键问题形成可执行结论。"]
    return (pieces + [pieces[-1]] * count)[:count]


def _presentation_slot_items(
    slide: dict[str, object],
    field: str,
    count: int,
    *,
    max_chars: int | None = None,
    pad: bool = True,
) -> list[str]:
    raw_items = slide.get(field)
    if isinstance(raw_items, list) and raw_items:
        values = []
        for item in raw_items:
            if isinstance(item, dict):
                label = str(item.get("label") or "").strip()
                detail = str(item.get("detail") or "").strip()
                values.append("\n".join(part for part in (label, detail) if part))
            elif item:
                values.append(str(item).strip())
        if values:
            selected = values[:count]
            if pad:
                selected = selected + [selected[-1]] * (count - len(selected))
            return [_presentation_compact_text(value, max_chars) for value in selected]
    points = _presentation_points(str(slide.get("body") or ""), count)
    return [_presentation_compact_text(point, max_chars) for point in points]


def _presentation_compact_text(text: str, max_chars: int | None) -> str:
    """Keep an editable slide label within the capacity of its assigned layout."""
    normalized = re.sub(r"\s+", " ", text).strip()
    if not max_chars or len(normalized) <= max_chars:
        return normalized

    boundary_start = max(0, int(max_chars * 0.55))
    boundary = max(
        (normalized.rfind(mark, boundary_start, max_chars) for mark in "。；;，,、"),
        default=-1,
    )
    if boundary >= boundary_start:
        return normalized[: boundary + 1][:max_chars]
    return f"{normalized[: max_chars - 1].rstrip()}…"


def _presentation_metric_detail(slide: dict[str, object], index: int) -> str:
    metrics = slide.get("metrics")
    if isinstance(metrics, list) and index < len(metrics) and isinstance(metrics[index], dict):
        return _presentation_compact_text(
            str(metrics[index].get("detail") or metrics[index].get("label") or "关键指标"),
            24,
        )
    return "关键指标"


def _presentation_metric_value(slide: dict[str, object], index: int) -> str:
    metrics = slide.get("metrics")
    if isinstance(metrics, list) and index < len(metrics) and isinstance(metrics[index], dict):
        return str(metrics[index].get("label") or "—")
    return "—"


def _presentation_image_path(slide: dict[str, object]) -> str | None:
    path = str(slide.get("image_path") or "").strip()
    return path if path and Path(path).is_file() else None


def _presentation_speaker_notes(slide: dict[str, object]) -> str:
    notes = str(slide.get("speaker_notes") or "").strip()
    if notes:
        return notes
    return f"讲解重点：{slide['key_message']}。补充说明：{slide['body']}"


def _presentation_content_summary(slides: list[dict[str, object]]) -> str:
    return "\n".join(
        f"{slide['title']}\n{slide['key_message']}\n{slide['body']}" for slide in slides
    )[:4000]


def _presentation_source_footer(source: str) -> str:
    """Keep the visible footer to one line; the full attribution remains in task data."""
    ids = list(dict.fromkeys(re.findall(r"S\d+", source)))
    if ids:
        return f"来源：{'、'.join(ids[:4])}"
    return _presentation_compact_text(source, 24)


def _presentation_layout_issues(result: dict) -> list[str]:
    """Normalize OfficeCLI findings into compact, actionable user-facing details."""
    if not result.get("success", True):
        return [str(result.get("error") or "OfficeCLI 未能完成版式检查")]
    data = result.get("data")
    if isinstance(data, list):
        issues = data
    elif isinstance(data, dict):
        issues = data.get("issues") or data.get("findings") or data.get("results") or []
    elif isinstance(data, str):
        return [data] if re.search(r"\[(?:O|C|S)\d+\]", data) else []
    else:
        return []

    details: list[str] = []
    for issue in issues:
        if isinstance(issue, dict):
            identifier = str(issue.get("id") or "版式问题")
            path = str(issue.get("path") or "")
            message = str(issue.get("message") or issue.get("detail") or "")
            slide = re.search(r"/slide\[(\d+)\]", path)
            prefix = f"第 {slide.group(1)} 页" if slide else identifier
            details.append(f"{prefix}：{message or identifier}")
        elif issue:
            details.append(str(issue))
    return details


def _presentation_has_blocking_issues(result: dict) -> bool:
    return bool(_presentation_layout_issues(result))


def _ppt_shape(
    text: str,
    x: str,
    y: str,
    width: str,
    height: str,
    *,
    size: str,
    color: str,
    bold: bool = False,
    align: str | None = None,
    valign: str | None = None,
) -> dict:
    props = {
        "text": text,
        "x": x,
        "y": y,
        "width": width,
        "height": height,
        "font": "Aptos",
        "size": size,
        "color": color,
    }
    if bold:
        props["bold"] = "true"
    if align:
        props["align"] = align
    if valign:
        props["valign"] = valign
    return {"command": "add", "parent": "/slide[last()]", "type": "shape", "props": props}


def _ppt_rect(x: str, y: str, width: str, height: str, fill: str) -> dict:
    return {
        "command": "add",
        "parent": "/slide[last()]",
        "type": "shape",
        "props": {
            "preset": "rect",
            "fill": fill,
            "line": "none",
            "x": x,
            "y": y,
            "width": width,
            "height": height,
        },
    }


def _ppt_picture(path: str, x: str, y: str, width: str, height: str) -> dict:
    return {
        "command": "add",
        "parent": "/slide[last()]",
        "type": "picture",
        "props": {
            "src": path,
            "x": x,
            "y": y,
            "width": width,
            "height": height,
            "alt": "演示文稿配图",
        },
    }


def _ppt_notes(text: str) -> dict:
    return {
        "command": "add",
        "parent": "/slide[last()]",
        "type": "notes",
        "props": {"text": text},
    }


def _get_session_content(content_id: str) -> Document | None:
    session_id = _require_session_id()
    store = get_document_store()
    content = store.get(content_id)
    if content is None or content.session_id != session_id:
        return None
    return content


def _serialize_content_summary(content: Document) -> dict:
    return {
        "id": content.id,
        "title": content.title,
        "content_type": content.content_type,
        "is_saved": content.is_saved,
        "output_format": content.output_format,
        "file_path": content.file_path,
        "updated_at": content.updated_at.isoformat(),
    }


def _serialize_content_detail(content: Document) -> dict:
    detail = _serialize_content_summary(content)
    detail.update(
        {
            "content": content.content,
            "created_at": content.created_at.isoformat(),
        }
    )
    return detail


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^\w\-]+", "_", name.strip(), flags=re.UNICODE).strip("_")
    return cleaned or "untitled"


def _next_available_path(output_dir: Path, stem: str, fmt: str) -> Path:
    output_path = output_dir / f"{stem}.{fmt}"
    counter = 1
    while output_path.exists():
        output_path = output_dir / f"{stem}_{counter}.{fmt}"
        counter += 1
    return output_path


def _write_docx(output_path: Path, title: str, content: str) -> None:
    """Build a polished, readable business-report DOCX from a draft."""
    from docx import Document as WordDocument
    from docx.shared import Inches, Pt

    document = WordDocument()
    section = document.sections[0]
    section.top_margin = Inches(0.85)
    section.bottom_margin = Inches(0.8)
    section.left_margin = Inches(0.85)
    section.right_margin = Inches(0.85)
    section.header_distance = Inches(0.3)
    section.footer_distance = Inches(0.35)

    _configure_docx_styles(document)
    clean_title = _sanitize_docx_text(title).strip() or "未命名文档"
    _add_docx_header_footer(section, clean_title)

    kicker = document.add_paragraph()
    kicker.paragraph_format.space_after = Pt(6)
    kicker_run = kicker.add_run("DOCFLOW  /  RESEARCH BRIEF")
    _set_run_font(kicker_run, size=9, color="2E74B5", bold=True)

    title_paragraph = document.add_paragraph()
    title_paragraph.paragraph_format.space_after = Pt(5)
    title_run = title_paragraph.add_run(clean_title)
    _set_run_font(title_run, size=24, color="0B2545", bold=True)

    meta = document.add_paragraph()
    meta.paragraph_format.space_after = Pt(16)
    meta_run = meta.add_run(f"结构化报告  ·  生成日期：{date.today().isoformat()}")
    _set_run_font(meta_run, size=9.5, color="667085")

    lines = [line.rstrip() for line in content.splitlines()]
    headings = [
        _sanitize_docx_text(line.lstrip("#")).strip()
        for line in lines
        if line.startswith("#") and line.lstrip("#").strip()
    ]
    if headings:
        nav_heading = document.add_paragraph("文档导航", style="Heading 2")
        nav_heading.paragraph_format.space_before = Pt(0)
        for heading in headings:
            nav = document.add_paragraph(style="List Bullet")
            nav.paragraph_format.space_after = Pt(2)
            nav.add_run(heading)
        document.add_paragraph().paragraph_format.space_after = Pt(2)

    table_lines: list[str] = []
    for raw_line in lines + [""]:
        line = raw_line.strip()
        if line.startswith("|") and line.endswith("|"):
            table_lines.append(line)
            continue
        if table_lines:
            _add_markdown_table(document, table_lines)
            table_lines = []
        if not line:
            continue
        if line.startswith("### "):
            document.add_paragraph(_sanitize_docx_text(line[4:]).strip(), style="Heading 3")
        elif line.startswith("## "):
            document.add_paragraph(_sanitize_docx_text(line[3:]).strip(), style="Heading 2")
        elif line.startswith("# "):
            document.add_paragraph(_sanitize_docx_text(line[2:]).strip(), style="Heading 1")
        elif line.startswith(("- ", "* ", "• ")):
            paragraph = document.add_paragraph(
                _sanitize_docx_text(line[2:]).strip(), style="List Bullet"
            )
            paragraph.paragraph_format.space_after = Pt(4)
        elif re.match(r"^\d+[.)、]\s+", line):
            paragraph = document.add_paragraph(
                _sanitize_docx_text(re.sub(r"^\d+[.)、]\s+", "", line)),
                style="List Number",
            )
            paragraph.paragraph_format.space_after = Pt(4)
        else:
            document.add_paragraph(_sanitize_docx_text(line), style="Normal")
    document.save(output_path)


def _configure_docx_styles(document) -> None:
    from docx.oxml.ns import qn
    from docx.shared import Inches, Pt, RGBColor

    normal = document.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "PingFang SC")
    normal.font.size = Pt(10.5)
    normal.font.color.rgb = RGBColor.from_string("243B53")
    normal.paragraph_format.space_after = Pt(7)
    normal.paragraph_format.line_spacing = 1.2

    for style_name, size, color, before, after in (
        ("Heading 1", 16, "2E74B5", 18, 8),
        ("Heading 2", 13, "2E74B5", 12, 6),
        ("Heading 3", 11.5, "1F4D78", 9, 4),
    ):
        style = document.styles[style_name]
        style.font.name = "Times New Roman"
        style._element.rPr.rFonts.set(qn("w:eastAsia"), "PingFang SC")
        style.font.size = Pt(size)
        style.font.bold = True
        style.font.color.rgb = RGBColor.from_string(color)
        style.paragraph_format.space_before = Pt(before)
        style.paragraph_format.space_after = Pt(after)
        style.paragraph_format.keep_with_next = True

    bullet = document.styles["List Bullet"]
    bullet.font.name = "Times New Roman"
    bullet._element.rPr.rFonts.set(qn("w:eastAsia"), "PingFang SC")
    bullet.font.size = Pt(10.5)
    bullet.paragraph_format.left_indent = Inches(0.5)
    bullet.paragraph_format.first_line_indent = Inches(-0.25)
    bullet.paragraph_format.space_after = Pt(4)
    bullet.paragraph_format.line_spacing = 1.15

    numbered = document.styles["List Number"]
    numbered.font.name = "Times New Roman"
    numbered._element.rPr.rFonts.set(qn("w:eastAsia"), "PingFang SC")
    numbered.font.size = Pt(10.5)
    numbered.paragraph_format.left_indent = Inches(0.5)
    numbered.paragraph_format.first_line_indent = Inches(-0.25)
    numbered.paragraph_format.space_after = Pt(4)
    numbered.paragraph_format.line_spacing = 1.15

    footer = document.styles["Footer"]
    footer.font.name = "Times New Roman"
    footer.font.size = Pt(8.5)
    footer.font.color.rgb = RGBColor.from_string("667085")


def _set_run_font(run, *, size: float, color: str, bold: bool = False) -> None:
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    run.font.name = "Times New Roman"
    r_fonts = run._element.get_or_add_rPr().get_or_add_rFonts()
    r_fonts.set(qn("w:ascii"), "Times New Roman")
    r_fonts.set(qn("w:hAnsi"), "Times New Roman")
    r_fonts.set(qn("w:eastAsia"), "PingFang SC")
    run.font.size = Pt(size)
    run.font.color.rgb = RGBColor.from_string(color)
    run.bold = bold


def _add_docx_header_footer(section, title: str) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    header = section.header.paragraphs[0]
    header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    header_run = header.add_run(f"DOCFLOW  |  {title.strip() or '报告'}")
    _set_run_font(header_run, size=8.5, color="667085", bold=True)

    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    footer_run = footer.add_run("DOCFLOW  ·  ")
    _set_run_font(footer_run, size=8.5, color="667085")
    _append_page_field(footer)


def _append_page_field(paragraph) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    run = paragraph.add_run("第 ")
    _set_run_font(run, size=8.5, color="667085")
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    paragraph._p.append(field)
    run = paragraph.add_run(" 页")
    _set_run_font(run, size=8.5, color="667085")


def _add_markdown_table(document, lines: list[str]) -> None:
    from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    rows = [
        [_sanitize_docx_text(cell).strip() for cell in line.strip("|").split("|")] for line in lines
    ]
    if len(rows) < 2 or all(re.fullmatch(r":?-{3,}:?", cell.replace(" ", "")) for cell in rows[1]):
        if len(rows) > 1:
            rows.pop(1)
    if not rows or len(rows[0]) < 2:
        for line in lines:
            document.add_paragraph(line, style="Normal")
        return

    column_count = len(rows[0])
    table = document.add_table(rows=0, cols=column_count)
    table.autofit = False
    for row_index, values in enumerate(rows):
        if len(values) != column_count:
            continue
        cells = table.add_row().cells
        for index, value in enumerate(values):
            cell = cells[index]
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            _set_cell_margins(cell, 80, 80, 120, 120)
            if row_index == 0:
                _set_cell_shading(cell, "E8EEF5")
            paragraph = cell.paragraphs[0]
            paragraph.paragraph_format.space_after = Pt(0)
            paragraph.alignment = (
                WD_ALIGN_PARAGRAPH.CENTER if row_index == 0 else WD_ALIGN_PARAGRAPH.LEFT
            )
            run = paragraph.add_run(value)
            _set_run_font(
                run,
                size=9.5,
                color="1F4D78" if row_index == 0 else "243B53",
                bold=row_index == 0,
            )
        if row_index == 0:
            _set_repeat_table_header(table.rows[-1])
    _set_table_geometry(table, column_count)
    document.add_paragraph().paragraph_format.space_after = Pt(2)


def _sanitize_docx_text(text: str) -> str:
    """Convert common inline Markdown to readable Word text before writing runs."""
    cleaned = str(text or "")
    cleaned = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", r"\1（\2）", cleaned)
    cleaned = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1（\2）", cleaned)
    cleaned = re.sub(r"(\*\*|__)(.+?)\1", r"\2", cleaned)
    cleaned = re.sub(r"~~(.+?)~~", r"\1", cleaned)
    cleaned = re.sub(r"(?<!\*)\*([^*]+)\*", r"\1", cleaned)
    cleaned = re.sub(r"(?<!_)_([^_]+)_", r"\1", cleaned)
    return cleaned.replace("`", "")


def _set_table_geometry(table, column_count: int) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    total_dxa = 9360
    width_dxa = total_dxa // column_count
    table_pr = table._tbl.tblPr
    width = OxmlElement("w:tblW")
    width.set(qn("w:w"), str(total_dxa))
    width.set(qn("w:type"), "dxa")
    table_pr.append(width)
    layout = OxmlElement("w:tblLayout")
    layout.set(qn("w:type"), "fixed")
    table_pr.append(layout)
    for row in table.rows:
        for cell in row.cells:
            cell.width = width_dxa
            tc_width = cell._tc.get_or_add_tcPr().first_child_found_in("w:tcW")
            if tc_width is None:
                tc_width = OxmlElement("w:tcW")
                cell._tc.get_or_add_tcPr().append(tc_width)
            tc_width.set(qn("w:w"), str(width_dxa))
            tc_width.set(qn("w:type"), "dxa")


def _set_cell_shading(cell, fill: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tc_pr = cell._tc.get_or_add_tcPr()
    shading = OxmlElement("w:shd")
    shading.set(qn("w:fill"), fill)
    tc_pr.append(shading)


def _set_cell_margins(cell, top: int, bottom: int, start: int, end: int) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tc_pr = cell._tc.get_or_add_tcPr()
    margins = OxmlElement("w:tcMar")
    for side, value in (("top", top), ("bottom", bottom), ("start", start), ("end", end)):
        node = OxmlElement(f"w:{side}")
        node.set(qn("w:w"), str(value))
        node.set(qn("w:type"), "dxa")
        margins.append(node)
    tc_pr.append(margins)


def _set_repeat_table_header(row) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tr_pr = row._tr.get_or_add_trPr()
    repeat = OxmlElement("w:tblHeader")
    repeat.set(qn("w:val"), "true")
    tr_pr.append(repeat)


web_search_schema = {
    "type": "function",
    "function": {
        "name": "web_search",
        "description": (
            "联网搜索，获取最新的网页信息。当用户提问涉及实时资讯、新闻、价格、天气、"
            "或其他需要联网才能回答的问题时使用。返回搜索结果的标题、摘要和链接。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "搜索关键词",
                },
                "max_results": {
                    "type": "integer",
                    "description": "返回结果数量，默认 5",
                },
            },
            "required": ["query"],
        },
    },
}


def web_search(query: str, max_results: int = 5) -> dict:
    """联网搜索，返回结构化的搜索结果"""
    api_key = settings.tavily_api_key
    if not api_key:
        return {"error": "未配置 TAVILY_API_KEY，无法使用搜索功能"}

    try:
        from tavily import TavilyClient
    except Exception as exc:
        return {"error": f"搜索客户端不可用: {exc}"}

    session = requests.Session()
    # The desktop environment may retain a stale local proxy.  Research must
    # not silently fail just because that proxy process is gone.
    session.trust_env = False
    client = TavilyClient(api_key=api_key, session=session)
    last_error: Exception | None = None
    for _attempt in range(2):
        try:
            response = client.search(
                query=query,
                max_results=max_results,
                search_depth="advanced",
                include_answer=False,
                include_raw_content=False,
            )
            raw_results = []
            for result in response.get("results", []):
                raw_results.append(
                    {
                        "title": result.get("title", ""),
                        "url": result.get("url", ""),
                        "snippet": result.get("content", ""),
                        "raw_content": result.get("raw_content", ""),
                        "score": result.get("score", 0),
                    }
                )
            results = _filter_search_results(query, raw_results, limit=max_results)
            return {"query": query, "results": results, "count": len(results)}
        except Exception as exc:
            last_error = exc
    return {"error": f"搜索失败（已重试 2 次）: {last_error}"}


def _filter_search_results(query: str, results: list[dict], limit: int = 5) -> list[dict]:
    """Remove obvious navigation/social noise before it reaches a generated report."""
    blocked_domains = {"facebook.com", "instagram.com", "x.com", "twitter.com", "tiktok.com"}
    noise_patterns = ("skip to content", "登录社区", "零基础必看", "人浏览", "欢迎在文末")
    filtered: list[dict] = []
    seen_urls: set[str] = set()
    seen_content: set[str] = set()
    for result in results:
        url = str(result.get("url") or "")
        host = urlparse(url).netloc.lower().removeprefix("www.")
        title = str(result.get("title") or "")
        text = " ".join(
            str(result.get(key) or "") for key in ("title", "content", "snippet", "raw_content")
        ).lower()
        is_noisy = any(pattern.lower() in text for pattern in noise_patterns)
        if not url or host in blocked_domains or is_noisy:
            continue
        snippet = str(result.get("content") or result.get("snippet") or "")
        canonical_url = _canonical_search_url(url)
        content_key = re.sub(r"[^\w\u4e00-\u9fff]+", "", f"{title} {snippet}".lower())[:240]
        if canonical_url in seen_urls or (content_key and content_key in seen_content):
            continue
        seen_urls.add(canonical_url)
        if content_key:
            seen_content.add(content_key)
        filtered.append(
            {
                "title": title,
                "url": url,
                "snippet": snippet,
            }
        )
        if len(filtered) >= limit:
            break
    return filtered


def _canonical_search_url(url: str) -> str:
    """Remove fragments and tracking parameters before duplicate comparison."""
    parsed = urlparse(url.strip())
    return urlunparse(
        (parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/"), "", "", "")
    )


M0_DISABLED_WRITE_TOOLS = {
    "create_xlsx",
    "set_xlsx",
    "add_xlsx",
    "remove_xlsx",
    "move_xlsx",
    "swap_xlsx",
    "raw_set_xlsx",
    "batch_xlsx",
    "import_xlsx",
}


def _is_m0_exposed_schema(schema: dict) -> bool:
    """Keep xlsx read-only while M0 converges document writes."""
    return schema.get("function", {}).get("name") not in M0_DISABLED_WRITE_TOOLS


BUILTIN_TOOLS = [
    list_contents_schema,
    read_content_schema,
    write_content_schema,
    edit_content_schema,
    save_content_schema,
    export_revised_content_as_docx_schema,
    list_document_templates_schema,
    render_document_template_schema,
    create_presentation_from_outline_schema,
    web_search_schema,
] + [schema for schema in OFFICECLI_SCHEMAS if _is_m0_exposed_schema(schema)]


BUILTIN_TOOL_FUNCS = {
    "list_contents": list_contents,
    "read_content": read_content,
    "write_content": write_content,
    "edit_content": edit_content,
    "save_content": save_content,
    "export_revised_content_as_docx": export_revised_content_as_docx,
    "list_document_templates": list_document_templates,
    "render_document_template": render_document_template,
    "create_presentation_from_outline": create_presentation_from_outline,
    "web_search": web_search,
    "create_docx": create_docx,
    "create_pptx": create_pptx,
    "view_docx": _with_resolved_office_file_path(view_docx),
    "view_xlsx": view_xlsx,
    "view_pptx": _with_resolved_office_file_path(view_pptx),
    "get_docx": _with_resolved_office_file_path(get_docx),
    "get_xlsx": get_xlsx,
    "get_pptx": _with_resolved_office_file_path(get_pptx),
    "query_docx": _with_resolved_office_file_path(query_docx),
    "query_xlsx": query_xlsx,
    "query_pptx": _with_resolved_office_file_path(query_pptx),
    "set_docx": _with_resolved_office_file_path(set_docx),
    "set_pptx": _with_resolved_office_file_path(set_pptx),
    "add_docx": _with_resolved_office_file_path(add_docx),
    "add_pptx": _with_resolved_office_file_path(add_pptx),
    "remove_docx": _with_resolved_office_file_path(remove_docx),
    "remove_pptx": _with_resolved_office_file_path(remove_pptx),
    "merge_document": _merge_document_with_resolved_template,
    "office_help": office_help,
    "move_docx": _with_resolved_office_file_path(move_docx),
    "move_pptx": _with_resolved_office_file_path(move_pptx),
    "swap_docx": _with_resolved_office_file_path(swap_docx),
    "swap_pptx": _with_resolved_office_file_path(swap_pptx),
    "validate_docx": _with_resolved_office_file_path(validate_docx),
    "validate_xlsx": validate_xlsx,
    "validate_pptx": _with_resolved_office_file_path(validate_pptx),
    "batch_docx": _with_resolved_office_file_path(batch_docx),
    "batch_pptx": _with_resolved_office_file_path(batch_pptx),
}


def get_tool_schemas() -> list[dict]:
    """返回所有工具的 schema（供 LLM 使用）"""
    return BUILTIN_TOOLS


def get_tool_func(name: str):
    """根据工具名获取执行函数"""
    return BUILTIN_TOOL_FUNCS.get(name)
