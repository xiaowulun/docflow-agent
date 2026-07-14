"""Plan schema 测试"""

from packages.schemas.plan import (
    SlideContract,
    ContentPlan,
)


def test_slide_contract_validates_content_with_sufficient_info():
    """测试内容契约验证通过的情况"""
    contract = SlideContract(
        page_number=1,
        title="AI 行业影响",
        content_type="data",
        required_elements=["指标"],
        min_effective_info=2,
    )

    slide_content = {
        "title": "AI 行业影响",
        "body": "AI 应用增长了 30%，例如在医疗领域的诊断准确率提升了 20%。",
    }

    issues = contract.validate_content(slide_content)

    # 应该通过验证
    assert len(issues) == 0


def test_slide_contract_validates_content_with_missing_info():
    """测试内容契约验证失败的情况"""
    contract = SlideContract(
        page_number=1,
        title="AI 行业影响",
        content_type="data",
        required_elements=["指标", "案例"],
        min_effective_info=3,
    )

    slide_content = {
        "title": "AI 行业影响",
        "body": "AI 非常重要。",  # 缺少有效信息
    }

    issues = contract.validate_content(slide_content)

    # 应该有验证问题
    assert len(issues) > 0
    assert any("有效信息不足" in issue for issue in issues)


def test_slide_contract_validates_required_elements():
    """测试必需元素验证"""
    contract = SlideContract(
        page_number=1,
        title="AI 行业影响",
        content_type="data",
        required_elements=["指标", "案例", "机制"],
    )

    # 缺少案例
    slide_content = {
        "title": "AI 行业影响",
        "body": "AI 应用增长了 30%，其原理是基于深度学习算法。",
    }

    issues = contract.validate_content(slide_content)

    # 应该检测到缺少案例
    assert any("案例" in issue for issue in issues)


def test_content_plan_gets_slide_contract():
    """测试获取指定页的内容契约"""
    plan = ContentPlan(
        topic="AI 行业影响",
        slide_contracts=[
            SlideContract(page_number=1, title="封面"),
            SlideContract(page_number=2, title="概述"),
            SlideContract(page_number=3, title="详细分析"),
        ],
    )

    contract = plan.get_slide_contract(2)
    assert contract is not None
    assert contract.title == "概述"

    # 不存在的页码
    contract = plan.get_slide_contract(10)
    assert contract is None


def test_content_plan_validates_all_slides():
    """测试验证所有幻灯片"""
    plan = ContentPlan(
        topic="AI 行业影响",
        slide_contracts=[
            SlideContract(
                page_number=1,
                title="封面",
                content_type="cover",
                min_effective_info=0,  # 封面不需要有效信息
            ),
            SlideContract(
                page_number=2,
                title="详细分析",
                content_type="data",
                min_effective_info=2,
            ),
        ],
    )

    slides = [
        {"title": "AI 行业影响", "body": "研究报告"},  # 封面，应该通过
        {"title": "详细分析", "body": "AI 非常重要。"},  # 内容不足，应该失败
    ]

    issues = plan.validate_all_slides(slides)

    # 第2页应该有问题
    assert 2 in issues
    assert len(issues[2]) > 0

    # 第1页应该没有问题
    assert 1 not in issues
