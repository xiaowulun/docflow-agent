import json

from apps.api.app.services.session_store import SessionStore
from packages.schemas.conversation import Message, Session


def test_session_store_save_persists_session_without_waiting_for_update(tmp_path):
    storage_dir = tmp_path / "sessions"
    store = SessionStore(storage_dir=storage_dir)
    session = store.create(Session(title="test", model="m"))

    session.messages.append(Message(role="user", content="hello"))
    store.save(session)

    payload = json.loads((storage_dir / f"{session.id}.json").read_text(encoding="utf-8"))
    assert payload["messages"][-1]["content"] == "hello"

    reloaded = SessionStore(storage_dir=storage_dir)
    assert reloaded.get(session.id).messages[-1].content == "hello"
