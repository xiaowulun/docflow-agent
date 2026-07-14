"""Verifier 测试"""

from packages.agent_core.verifier import (
    detect_slide_repetition,
    validate_slide_content,
    verify_pptx_visual,
    _calculate_slide_similarity,
    _text_similarity,
)


def test_detect_slide_repetition_finds_similar_slides():
    """测试检测幻灯片重复"""
    slides = [
        {
            "title": "AI 对医疗行业的影响",
            "body": "AI 正在改变医疗行业的多个方面，包括诊断、治疗和药物研发。",
            "key_points": ["诊断", "治疗", "药物研发"],
        },
        {
            "title": "AI 对医疗行业的影响",  # 重复标题
            "body": "AI 正在改变医疗行业的多个方面，包括诊断、治疗和药物研发。",  # 重复内容
            "key_points": ["诊断", "治疗", "药物研发"],
        },
        {
            "title": "AI 对教育行业的影响",
            "body": "AI 正在改变教育行业的多个方面，包括个性化学习、智能辅导和自动评估。",
            "key_points": ["个性化学习", "智能辅导", "自动评估"],
        },
    ]

    repetitions = detect_slide_repetition(slides)

    assert len(repetitions) == 1
    assert repetitions[0]["slide1"] == 0
    assert repetitions[0]["slide2"] == 1
    assert repetitions[0]["similarity"] > 0.7


def test_detect_slide_repetition_ignores_different_slides():
    """测试不重复的幻灯片不会被检测为重复"""
    slides = [
        {
            "title": "AI 对医疗行业的影响",
            "body": "AI 正在改变医疗行业的多个方面。",
            "key_points": ["诊断", "治疗"],
        },
        {
            "title": "AI 对教育行业的影响",
            "body": "AI 正在改变教育行业的多个方面。",
            "key_points": ["个性化学习", "智能辅导"],
        },
    ]

    repetitions = detect_slide_repetition(slides)

    assert len(repetitions) == 0


def test_validate_slide_content_finds_missing_effective_info():
    """测试检测缺少有效信息的幻灯片"""
    slide = {
        "title": "AI 行业影响",
        "body": "AI 非常重要，意义重大。",  # 泛化内容，缺少具体信息
    }

    issues = validate_slide_content(slide)

    assert len(issues) > 0
    # 应该检测到内容泛化
    assert any("泛化" in issue for issue in issues)


def test_validate_slide_content_passes_good_content():
    """测试通过内容质量验证的幻灯片"""
    slide = {
        "title": "AI 对医疗行业的影响",
        "body": "AI 在医疗领域的应用增长了 30%，例如在影像诊断中，AI 系统可以自动识别病变区域，提高了诊断准确率。",
    }

    issues = validate_slide_content(slide)

    assert len(issues) == 0


def test_calculate_slide_similarity_returns_high_score_for_similar_slides():
    """测试相似幻灯片的相似度计算"""
    slide1 = {
        "title": "AI 行业影响",
        "body": "AI 正在改变多个行业",
        "key_points": ["医疗", "教育"],
    }
    slide2 = {
        "title": "AI 行业影响",
        "body": "AI 正在改变多个行业",
        "key_points": ["医疗", "教育"],
    }

    similarity = _calculate_slide_similarity(slide1, slide2)

    assert similarity > 0.8


def test_calculate_slide_similarity_returns_low_score_for_different_slides():
    """测试不同幻灯片的相似度计算"""
    slide1 = {
        "title": "AI 行业影响",
        "body": "AI 正在改变多个行业",
        "key_points": ["医疗", "教育"],
    }
    slide2 = {
        "title": "气候变化",
        "body": "全球变暖导致海平面上升",
        "key_points": ["温度", "海平面"],
    }

    similarity = _calculate_slide_similarity(slide1, slide2)

    assert similarity < 0.3


def test_text_similarity_returns_correct_score():
    """测试文本相似度计算"""
    text1 = "AI 正在改变多个行业"
    text2 = "AI 正在改变医疗行业"

    similarity = _text_similarity(text1, text2)

    # 应该有一定相似度
    assert 0 < similarity < 1


def test_text_similarity_returns_zero_for_empty_strings():
    """测试空字符串的相似度"""
    assert _text_similarity("", "hello") == 0
    assert _text_similarity("hello", "") == 0
    assert _text_similarity("", "") == 0


def test_verify_pptx_visual_checks_title_wrap():
    """测试标题换行检测"""
    slides = [
        {
            "title": "这是一个非常非常非常非常非常非常非常非常非常非常非常非常非常非常长的标题",  # 超过30字符
            "body": "内容",
        },
    ]

    results = verify_pptx_visual(slides)

    assert len(results) == 1
    assert not results[0].passed
    assert any(
        check.check_type == "title_wrap" and not check.passed
        for check in results[0].checks
    )


def test_verify_pptx_visual_passes_short_title():
    """测试短标题通过检测"""
    slides = [
        {
            "title": "AI 行业影响",  # 短标题
            "body": "详细内容描述，包含足够的信息来说明问题。",
        },
    ]

    results = verify_pptx_visual(slides)

    assert len(results) == 1
    assert results[0].passed


def test_verify_pptx_visual_checks_excessive_whitespace():
    """测试过度留白检测"""
    slides = [
        {
            "title": "",  # 空标题
            "body": "",  # 空内容
        },
    ]

    results = verify_pptx_visual(slides)

    assert len(results) == 1
    assert not results[0].passed
    assert any(
        check.check_type == "excessive_whitespace" and not check.passed
        for check in results[0].checks
    )
