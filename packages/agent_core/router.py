"""
Router - 任务类型判断

根据用户输入和文件类型，判断任务属于哪种类型。
决定后续走哪个 Analyzer 和工具链。
"""

from packages.schemas.file import FileType
from packages.schemas.task import ExecutionPath, RuntimeMode, TaskType


def route_request(
    user_input: str,
    *,
    has_files: bool = False,
    file_types: list[FileType] | None = None,
) -> tuple[RuntimeMode, ExecutionPath]:
    """
    在统一 chat 入口下判断本轮请求的执行路径。

    返回:
        (runtime_mode, execution_path)
    """
    text = (user_input or "").strip().lower()
    file_types = file_types or []

    document_keywords = [
        "ppt",
        "powerpoint",
        "幻灯片",
        "word",
        "docx",
        "文档",
        "报告",
        "excel",
        "xlsx",
        "表格",
        "pdf",
    ]
    research_keywords = [
        "搜索",
        "搜集",
        "收集",
        "调研",
        "研究",
        "资料",
        "最新",
        "最近",
        "查一下",
        "web_search",
    ]
    no_document_hints = [
        "先不要做文档",
        "不用做文档",
        "不做文档",
        "先别做ppt",
        "先别做word",
        "只查资料",
    ]
    from_context_hints = [
        "基于我上传",
        "根据我上传",
        "基于这份",
        "根据这份",
        "基于刚才",
        "根据刚才",
        "刚才的资料",
        "上面的资料",
        "这些资料",
        "按这个文件",
        "改写",
        "修改",
        "重写",
        "润色",
        "整理成",
    ]

    wants_document = any(keyword in text for keyword in document_keywords)
    wants_research = any(keyword in text for keyword in research_keywords)
    explicitly_no_document = any(hint in text for hint in no_document_hints)
    can_work_from_context = has_files or bool(file_types) or any(
        hint in text for hint in from_context_hints
    )

    if explicitly_no_document:
        return RuntimeMode.RESEARCH, ExecutionPath.RESEARCH_ONLY

    if wants_document:
        if can_work_from_context:
            return RuntimeMode.DOCUMENT, ExecutionPath.DOCUMENT_FROM_CONTEXT
        return RuntimeMode.DOCUMENT, ExecutionPath.RESEARCH_THEN_DOCUMENT

    if wants_research:
        return RuntimeMode.RESEARCH, ExecutionPath.RESEARCH_ONLY

    return RuntimeMode.CHAT, ExecutionPath.CHAT_ONLY


def classify_task(user_input: str, file_type: FileType) -> TaskType:
    """
    根据用户输入和文件类型判断任务类型。

    Args:
        user_input: 用户的自然语言指令
        file_type: 上传文件的类型

    Returns:
        TaskType 枚举值
    """
    input_lower = user_input.lower()

    # 关键词匹配
    read_keywords = ["读取", "提取", "查看", "读", "获取", "解析", "分析"]
    write_keywords = ["写入", "填充", "替换", "修改", "填写", "插入", "更新"]
    export_keywords = ["导出", "生成", "输出", "转换"]

    is_read = any(kw in input_lower for kw in read_keywords)
    is_write = any(kw in input_lower for kw in write_keywords)
    is_export = any(kw in input_lower for kw in export_keywords)

    if file_type == FileType.WORD:
        if is_write:
            return TaskType.WORD_WRITE
        return TaskType.WORD_READ

    elif file_type == FileType.EXCEL:
        if is_write:
            return TaskType.EXCEL_WRITE
        return TaskType.EXCEL_READ

    elif file_type == FileType.PDF:
        if is_export:
            return TaskType.PDF_EXPORT
        return TaskType.PDF_READ

    return TaskType.UNKNOWN
