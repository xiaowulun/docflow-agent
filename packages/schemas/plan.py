"""
执行计划数据模型

Planner 生成结构化计划，描述要执行的操作列表。
每一步是一个 Action，包含工具名和参数。
"""

from enum import StrEnum
from uuid import uuid4

from pydantic import BaseModel, Field


class ActionType(StrEnum):
    """操作类型"""

    READ = "read"  # 只读操作
    WRITE = "write"  # 写入操作（需要确认）
    EXPORT = "export"  # 导出操作（需要确认）


class Action(BaseModel):
    """单个执行步骤"""

    action_id: str = Field(default_factory=lambda: uuid4().hex[:8])
    tool_name: str  # 对应 registry 中注册的工具名
    action_type: ActionType
    description: str  # 人类可读的描述
    params: dict = Field(default_factory=dict)  # 工具参数
    requires_confirmation: bool = True  # 写入/导出操作必须确认


class ExecutionPlan(BaseModel):
    """执行计划"""

    plan_id: str = Field(default_factory=lambda: uuid4().hex)
    task_id: str
    intent: str  # 用户意图的结构化描述
    actions: list[Action] = Field(default_factory=list)
    uncertainties: list[str] = Field(default_factory=list)  # 不确定项
    expected_output: str = ""  # 预期输出描述

    def get_confirmation_required_actions(self) -> list[Action]:
        """获取所有需要用户确认的步骤"""
        return [a for a in self.actions if a.requires_confirmation]

    def get_writable_actions(self) -> list[Action]:
        """获取所有需要写入的操作"""
        return [a for a in self.actions if a.action_type in (ActionType.WRITE, ActionType.EXPORT)]

    def needs_confirmation(self) -> bool:
        """是否需要用户确认"""
        return bool(self.uncertainties) or any(a.requires_confirmation for a in self.actions)


class SlideContract(BaseModel):
    """每页内容契约"""

    page_number: int
    title: str
    content_type: str = (
        "section"  # cover | section | data | comparison | process | case | conclusion
    )
    required_elements: list[str] = Field(default_factory=list)  # 必须包含的元素类型
    min_effective_info: int = 3  # 最少有效信息条数
    key_points: list[str] = Field(default_factory=list)  # 关键要点
    data_requirements: list[str] = Field(default_factory=list)  # 数据需求
    avoid_repetition_with: list[int] = Field(default_factory=list)  # 避免与哪些页面重复
    layout_hint: str | None = None  # 版式提示

    def validate_content(self, slide_content: dict) -> list[str]:
        """验证幻灯片内容是否符合契约"""
        issues = []

        # 检查最少有效信息
        effective_info_count = 0
        content_str = str(slide_content)

        # 检查指标
        if any(kw in content_str for kw in ["%", "万", "亿", "增长", "下降", "提升"]):
            effective_info_count += 1

        # 检查案例
        if any(kw in content_str for kw in ["案例", "例如", "比如", "具体"]):
            effective_info_count += 1

        # 检查机制
        if any(kw in content_str for kw in ["机制", "原理", "流程", "方法", "策略"]):
            effective_info_count += 1

        if effective_info_count < self.min_effective_info:
            issues.append(
                f"有效信息不足（当前{effective_info_count}条，要求{self.min_effective_info}条）"
            )

        # 检查必需元素
        for element in self.required_elements:
            if element == "指标" and not any(kw in content_str for kw in ["%", "万", "亿"]):
                issues.append("缺少指标数据")
            elif element == "案例" and not any(kw in content_str for kw in ["案例", "例如"]):
                issues.append("缺少具体案例")
            elif element == "机制" and not any(
                kw in content_str for kw in ["机制", "原理", "流程"]
            ):
                issues.append("缺少机制说明")

        return issues


class ContentPlan(BaseModel):
    """内容规划"""

    topic: str
    target_audience: str = "general"
    slide_contracts: list[SlideContract] = Field(default_factory=list)
    total_pages: int = 0
    key_messages: list[str] = Field(default_factory=list)  # 全局关键信息

    def get_slide_contract(self, page_number: int) -> SlideContract | None:
        """获取指定页的内容契约"""
        for contract in self.slide_contracts:
            if contract.page_number == page_number:
                return contract
        return None

    def validate_all_slides(self, slides: list[dict]) -> dict[int, list[str]]:
        """验证所有幻灯片内容"""
        all_issues: dict[int, list[str]] = {}
        for i, slide in enumerate(slides):
            contract = self.get_slide_contract(i + 1)
            if contract:
                issues = contract.validate_content(slide)
                if issues:
                    all_issues[i + 1] = issues
        return all_issues
