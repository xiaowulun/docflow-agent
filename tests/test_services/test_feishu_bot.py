from apps.api.app.services.feishu_bot import FeishuBotService


def test_extract_text_removes_feishu_mentions():
    service = FeishuBotService.__new__(FeishuBotService)

    text = service._extract_text(
        '{"text":"<at user_id=\\"ou_xxx\\">DocFlow</at> 帮我写个周报 @_user_1"}'
    )

    assert text == "帮我写个周报"


def test_build_conversation_key_uses_chat_scope():
    service = FeishuBotService.__new__(FeishuBotService)

    inbound = type(
        "Inbound",
        (),
        {"chat_type": "group", "chat_id": "oc_123"},
    )()

    assert service._build_conversation_key(inbound) == "group:oc_123"
