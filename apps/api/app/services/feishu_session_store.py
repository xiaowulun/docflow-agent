"""
Feishu Session Store

持久化飞书会话到 DocFlow 会话 ID 的映射，保证机器人重启后还能续上下文。
"""

import json
import threading
from pathlib import Path

_FEISHU_SESSIONS_FILE = Path("storage/feishu_sessions.json")


class FeishuSessionStore:
    """飞书会话映射存储。"""

    def __init__(self, storage_path: Path | None = None):
        self._storage_path = storage_path or _FEISHU_SESSIONS_FILE
        self._storage_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._session_map: dict[str, str] = {}
        self._load_all()

    def _load_all(self) -> None:
        if not self._storage_path.exists():
            return
        try:
            data = json.loads(self._storage_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._session_map = {str(k): str(v) for k, v in data.items()}
        except Exception:
            self._session_map = {}

    def _save_all(self) -> None:
        self._storage_path.write_text(
            json.dumps(self._session_map, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def get(self, conversation_key: str) -> str | None:
        with self._lock:
            return self._session_map.get(conversation_key)

    def set(self, conversation_key: str, session_id: str) -> None:
        with self._lock:
            self._session_map[conversation_key] = session_id
            self._save_all()

    def size(self) -> int:
        with self._lock:
            return len(self._session_map)


_store: FeishuSessionStore | None = None


def get_feishu_session_store() -> FeishuSessionStore:
    global _store
    if _store is None:
        _store = FeishuSessionStore()
    return _store
