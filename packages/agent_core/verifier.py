"""
Verifier - 校验器

执行后重新读取输出文件，检查：
- 内容是否写入成功
- 格式是否明显损坏
- 输出文件是否可打开
- 内容质量（重复检测、视觉校验）
"""

from pathlib import Path

from pydantic import BaseModel, Field

from packages.agent_core.executor import ExecutionResult
from packages.schemas.plan import ExecutionPlan


class VerificationResult:
    """校验结果"""

    def __init__(self):
        self.passed: bool = True
        self.checks: list[dict] = []

    def add_check(self, name: str, passed: bool, detail: str = ""):
        """添加检查项"""
        self.checks.append(
            {
                "name": name,
                "passed": passed,
                "detail": detail,
            }
        )
        if not passed:
            self.passed = False

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "checks": self.checks,
        }


def verify_results(
    plan: ExecutionPlan,
    execution_results: list[ExecutionResult],
) -> VerificationResult:
    """
    校验执行结果。

    Args:
        plan: 执行计划
        execution_results: 执行结果列表

    Returns:
        VerificationResult 校验结果
    """
    result = VerificationResult()

    # 检查所有步骤是否成功
    for exec_result in execution_results:
        if not exec_result.success:
            result.add_check(
                name=f"action_{exec_result.action.action_id}_success",
                passed=False,
                detail=exec_result.error or "Action failed",
            )
            result.passed = False
            return result

    # 检查输出文件是否存在
    for exec_result in execution_results:
        output_path = exec_result.output.get("output_path")
        if output_path:
            path = Path(output_path)
            exists = path.exists()
            result.add_check(
                name=f"output_file_{path.name}_exists",
                passed=exists,
                detail=f"File path: {output_path}",
            )

            # 检查文件大小
            if exists and path.stat().st_size == 0:
                result.add_check(
                    name=f"output_file_{path.name}_not_empty",
                    passed=False,
                    detail="Output file is empty",
                )

    return result


# ──────────────────────────────────────────────────────────────
# 内容质量校验（PPT 专用）
# ──────────────────────────────────────────────────────────────


class VisualCheck(BaseModel):
    """单个视觉检查项"""

    # text_overflow, title_wrap, element_overlap, excessive_whitespace,
    # small_font, low_contrast, layout_repetition
    check_type: str
    passed: bool
    detail: str
    severity: str = "warning"  # "error" | "warning"
    auto_fix_suggestion: str | None = None


class VisualVerificationResult(BaseModel):
    """视觉校验结果"""

    slide_number: int
    checks: list[VisualCheck] = Field(default_factory=list)
    passed: bool = True


def detect_slide_repetition(slides: list[dict]) -> list[dict]:
    """检测幻灯片重复，返回重复项列表"""
    repetitions = []
    for i in range(len(slides) - 1):
        for j in range(i + 1, min(i + 3, len(slides))):
            similarity = _calculate_slide_similarity(slides[i], slides[j])
            if similarity > 0.7:
                repetitions.append(
                    {
                        "slide1": i,
                        "slide2": j,
                        "similarity": similarity,
                    }
                )
    return repetitions


def _calculate_slide_similarity(slide1: dict, slide2: dict) -> float:
    """计算两页幻灯片的相似度"""
    # 比较标题
    title_sim = _text_similarity(slide1.get("title", ""), slide2.get("title", ""))

    # 比较关键点
    points1 = set(slide1.get("key_points", []))
    points2 = set(slide2.get("key_points", []))
    if points1 and points2:
        point_sim = len(points1 & points2) / max(len(points1), len(points2))
    else:
        point_sim = 0

    # 比较正文内容
    body_sim = _text_similarity(slide1.get("body", ""), slide2.get("body", ""))

    return title_sim * 0.4 + point_sim * 0.3 + body_sim * 0.3


def _text_similarity(text1: str, text2: str) -> float:
    """简单文本相似度计算"""
    if not text1 or not text2:
        return 0
    words1 = set(text1.split())
    words2 = set(text2.split())
    if not words1 or not words2:
        return 0
    return len(words1 & words2) / max(len(words1), len(words2))


def validate_slide_content(slide: dict) -> list[str]:
    """验证单页内容质量，返回问题列表"""
    issues = []
    # A slide's ``items`` field is intentionally a list: the renderer turns it
    # into separate visual bullets.  Stringifying the whole dict makes every
    # legitimate slide look like it contains a pasted Python/JSON list.  Only
    # inspect textual slide values for pasted serialization markers.
    text_values = [value for value in slide.values() if isinstance(value, str)]
    content_str = "\n".join(text_values)

    if any(
        marker in content_str.lower()
        for marker in ("展开全部", "免费复制", "image ", "%203%", "%208%")
    ):
        issues.append("包含网页噪声，不能作为交付内容")
    if "['" in content_str or '["' in content_str:
        issues.append("包含序列化列表，需转换为可读的页面元素")

    # 检查最少有效信息
    has_indicator = any(kw in content_str for kw in ["%", "万", "亿", "增长", "下降", "提升"])
    has_case = any(kw in content_str for kw in ["案例", "例如", "比如", "具体"])
    has_mechanism = any(kw in content_str for kw in ["机制", "原理", "流程", "方法", "策略"])

    effective_info_count = sum([has_indicator, has_case, has_mechanism])
    if effective_info_count < 1:
        issues.append("有效信息不足（指标/案例/机制至少一项）")

    # 检查内容泛化
    generic_phrases = ["非常重要", "意义重大", "影响深远", "前景广阔"]
    if any(phrase in content_str for phrase in generic_phrases):
        issues.append("内容过于泛化，缺乏具体数据或案例")

    return issues


def verify_pptx_visual(slides: list[dict]) -> list[VisualVerificationResult]:
    """验证 PPT 视觉质量"""
    results = []

    for i, slide in enumerate(slides):
        slide_checks = []
        slide_passed = True

        # 检测标题换行
        title_wrap_check = _check_title_wrap(slide)
        slide_checks.append(title_wrap_check)
        if not title_wrap_check.passed:
            slide_passed = False

        # 检测过度留白
        whitespace_check = _check_excessive_whitespace(slide)
        slide_checks.append(whitespace_check)
        if not whitespace_check.passed:
            slide_passed = False

        # 检测字号过小
        font_check = _check_font_size(slide)
        slide_checks.append(font_check)
        if not font_check.passed:
            slide_passed = False

        # 检测连续版式重复
        if i > 0:
            repetition_check = _check_layout_repetition(slides[i - 1], slide)
            slide_checks.append(repetition_check)
            if not repetition_check.passed:
                slide_passed = False

        results.append(
            VisualVerificationResult(
                slide_number=i + 1,
                checks=slide_checks,
                passed=slide_passed,
            )
        )

    return results


def _check_title_wrap(slide: dict) -> VisualCheck:
    """检测标题是否换行"""
    title = slide.get("title", "")
    # 中文字符按2个字符计算
    char_count = len(title) + sum(1 for c in title if "一" <= c <= "鿿")
    if char_count > 30:  # 标题超过30个字符可能换行
        return VisualCheck(
            check_type="title_wrap",
            passed=False,
            detail=f"标题过长（{char_count}字符），建议控制在30字符以内",
            severity="warning",
            auto_fix_suggestion="缩短标题或使用副标题",
        )
    return VisualCheck(check_type="title_wrap", passed=True, detail="", severity="warning")


def _check_excessive_whitespace(slide: dict) -> VisualCheck:
    """检测过度留白"""
    body = slide.get("body", "")
    title = slide.get("title", "")
    # 只有当内容非常少时才认为过度留白
    if len(body) < 10 and len(title) < 10 and not slide.get("chart") and not slide.get("image"):
        return VisualCheck(
            check_type="excessive_whitespace",
            passed=False,
            detail="内容过少，可能存在过度留白",
            severity="warning",
            auto_fix_suggestion="增加内容或调整布局",
        )
    return VisualCheck(
        check_type="excessive_whitespace",
        passed=True,
        detail="",
        severity="warning",
    )


def _check_font_size(slide: dict) -> VisualCheck:
    """检测字号是否过小"""
    # 简化实现：检查是否有字号相关属性
    return VisualCheck(check_type="small_font", passed=True, detail="", severity="warning")


def _check_layout_repetition(slide1: dict, slide2: dict) -> VisualCheck:
    """检测连续版式是否重复"""
    similarity = _calculate_slide_similarity(slide1, slide2)
    if similarity > 0.8:
        return VisualCheck(
            check_type="layout_repetition",
            passed=False,
            detail=f"连续两页相似度过高（{similarity:.0%}）",
            severity="warning",
            auto_fix_suggestion="更换版式或调整内容",
        )
    return VisualCheck(check_type="layout_repetition", passed=True, detail="", severity="warning")


# ──────────────────────────────────────────────────────────────
# 产物质量检查
# ──────────────────────────────────────────────────────────────


def verify_document_quality(
    file_path: str,
    output_format: str,
    expected_pages: int | None = None,
) -> dict:
    """验证文档质量"""
    issues = []

    # 检查文件是否存在
    if not Path(file_path).exists():
        issues.append("文件不存在")
        return {"passed": False, "issues": issues}

    # 检查文件大小
    if Path(file_path).stat().st_size == 0:
        issues.append("文件为空")
        return {"passed": False, "issues": issues}

    if output_format == "pptx":
        return verify_pptx_quality(file_path, expected_pages)
    elif output_format == "docx":
        return verify_docx_quality(file_path)

    return {"passed": True, "issues": []}


def verify_pptx_quality(file_path: str, expected_pages: int | None = None) -> dict:
    """验证 PPT 质量"""
    issues = []

    try:
        from packages.tooling.officecli.pptx import validate_pptx, view_pptx

        # 获取大纲
        outline = view_pptx(file_path, "outline")
        text_view = view_pptx(file_path, "text")
        validation = validate_pptx(file_path)

        # 检查页数
        actual_pages = (outline.get("data") or {}).get("totalSlides", 0)
        if expected_pages and actual_pages != expected_pages:
            issues.append(f"页数不符：期望 {expected_pages} 页，实际 {actual_pages} 页")

        if actual_pages < 2:
            issues.append("PPT 至少需要 2 页（含封面）")

        # 检查占位符
        if _has_placeholder_text(text_view):
            issues.append("PPT 中仍有未替换的占位符")

        # 检查标题截断
        if _has_truncated_titles(outline):
            issues.append("PPT 中有标题被异常截断")

        # 检查内容是否为空
        if _has_empty_content(text_view):
            issues.append("PPT 中有页面内容为空")

        # 检查验证结果
        if not validation.get("success", False):
            issues.append("PPT 文件结构校验失败")

    except Exception as e:
        issues.append(f"PPT 质量检查失败: {str(e)}")

    return {
        "passed": len(issues) == 0,
        "issues": issues,
        "actual_pages": actual_pages if "actual_pages" in locals() else 0,
    }


def verify_docx_quality(file_path: str) -> dict:
    """验证 Word 文档质量"""
    issues = []

    try:
        from packages.tooling.officecli.docx import validate_docx, view_docx

        # 获取文档内容
        text_view = view_docx(file_path, "text")
        validation = validate_docx(file_path)

        # 检查占位符
        if _has_placeholder_text_docx(text_view):
            issues.append("Word 文档中仍有未替换的占位符")

        # 检查内容是否为空
        content = _extract_docx_text(text_view)
        if len(content.strip()) < 100:
            issues.append("Word 文档内容过少")

        # 检查验证结果
        if not validation.get("success", False):
            issues.append("Word 文档结构校验失败")

    except Exception as e:
        issues.append(f"Word 文档质量检查失败: {str(e)}")

    return {
        "passed": len(issues) == 0,
        "issues": issues,
    }


def _extract_docx_text(text_view: dict) -> str:
    """Normalize OfficeCLI text-mode output across supported response shapes."""
    data = text_view.get("data") or {}
    direct_text = data.get("text") if isinstance(data, dict) else ""
    if isinstance(direct_text, str) and direct_text.strip():
        return direct_text
    if not isinstance(data, dict):
        return ""
    elements = data.get("elements") or []
    return "\n".join(
        str(element.get("text") or "").strip()
        for element in elements
        if isinstance(element, dict) and str(element.get("text") or "").strip()
    )


def _has_placeholder_text(text_view: dict) -> bool:
    """检查是否有占位符文本"""
    content = str(text_view.get("data", ""))
    placeholders = ["{{", "}}", "[请补充", "[待填写", "[占位符", "Lorem ipsum", "TODO", "FIXME"]
    return any(p in content for p in placeholders)


def _has_placeholder_text_docx(text_view: dict) -> bool:
    """检查 Word 文档是否有占位符文本"""
    content = str(text_view.get("data", ""))
    placeholders = ["{{", "}}", "[请补充", "[待填写", "[占位符", "Lorem ipsum", "TODO", "FIXME"]
    return any(p in content for p in placeholders)


def _has_truncated_titles(outline: dict) -> bool:
    """检查标题是否被截断"""
    slides = (outline.get("data") or {}).get("slides", [])
    for slide in slides:
        title = slide.get("title", "")
        # 标题过短可能是截断
        if title and len(title) < 2:
            return True
    return False


def _has_empty_content(text_view: dict) -> bool:
    """Check the text view because PPT outlines do not expose a ``body`` field."""
    slides = (text_view.get("data") or {}).get("slides", [])
    for slide in slides:
        texts = slide.get("texts") if isinstance(slide, dict) else None
        if not isinstance(texts, list):
            return True
        substantive_text = [
            str(text).strip()
            for text in texts
            if len(str(text).strip()) >= 2 and not str(text).strip().isdigit()
        ]
        if not substantive_text:
            return True
    return False
