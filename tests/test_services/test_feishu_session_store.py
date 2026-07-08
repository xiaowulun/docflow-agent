from apps.api.app.services.feishu_session_store import FeishuSessionStore


def test_feishu_session_store_persists_mapping(tmp_path):
    storage_path = tmp_path / "feishu_sessions.json"
    store = FeishuSessionStore(storage_path=storage_path)

    store.set("p2p:chat_1", "session_1")

    reloaded = FeishuSessionStore(storage_path=storage_path)
    assert reloaded.get("p2p:chat_1") == "session_1"
    assert reloaded.size() == 1
