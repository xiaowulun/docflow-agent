"""SQLite-backed task snapshots, quality assessments, and user feedback."""

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from config import settings


class TaskQualityStore:
    """Persist document task state and quality signals independently of process memory."""

    def __init__(self, database_path: Path | None = None) -> None:
        self._database_path = database_path or settings.sqlite_path
        self._database_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._database_path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS document_tasks (
                    task_id TEXT PRIMARY KEY,
                    session_id TEXT,
                    status TEXT NOT NULL,
                    task_event_json TEXT NOT NULL,
                    task_snapshot_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS task_quality_assessments (
                    task_id TEXT PRIMARY KEY REFERENCES document_tasks(task_id),
                    status TEXT NOT NULL,
                    execution_success INTEGER,
                    verification_passed INTEGER,
                    verification_checks_json TEXT,
                    error_message TEXT,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS task_feedback (
                    feedback_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL REFERENCES document_tasks(task_id),
                    session_id TEXT,
                    category TEXT NOT NULL,
                    helpful INTEGER,
                    comment TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_document_tasks_session
                    ON document_tasks(session_id, updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_task_feedback_task
                    ON task_feedback(task_id, created_at DESC);
                """
            )

    @staticmethod
    def _now() -> str:
        return datetime.now().isoformat()

    @staticmethod
    def _decode(value: str | None, fallback):
        if not value:
            return fallback
        return json.loads(value)

    def upsert_task_event(self, task_event: dict, *, session_id: str | None = None) -> None:
        """Record the newest event; terminal events retain their verifier evidence."""
        task_id = str(task_event.get("task_id") or "").strip()
        if not task_id:
            return

        result = task_event.get("result") or {}
        verification = result.get("verification") if isinstance(result, dict) else None
        snapshot = task_event.get("task_snapshot")
        now = self._now()
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO document_tasks (
                    task_id, session_id, status, task_event_json, task_snapshot_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    session_id = COALESCE(excluded.session_id, document_tasks.session_id),
                    status = excluded.status,
                    task_event_json = excluded.task_event_json,
                    task_snapshot_json = COALESCE(
                        excluded.task_snapshot_json, document_tasks.task_snapshot_json
                    ),
                    updated_at = excluded.updated_at
                """,
                (
                    task_id,
                    session_id,
                    str(task_event.get("status") or "unknown"),
                    json.dumps(task_event, ensure_ascii=False),
                    json.dumps(snapshot, ensure_ascii=False) if snapshot is not None else None,
                    now,
                    now,
                ),
            )
            connection.execute(
                """
                INSERT INTO task_quality_assessments (
                    task_id, status, execution_success, verification_passed,
                    verification_checks_json, error_message, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    status = excluded.status,
                    execution_success = COALESCE(
                        excluded.execution_success, task_quality_assessments.execution_success
                    ),
                    verification_passed = COALESCE(
                        excluded.verification_passed, task_quality_assessments.verification_passed
                    ),
                    verification_checks_json = COALESCE(
                        excluded.verification_checks_json,
                        task_quality_assessments.verification_checks_json
                    ),
                    error_message = COALESCE(
                        excluded.error_message, task_quality_assessments.error_message
                    ),
                    updated_at = excluded.updated_at
                """,
                (
                    task_id,
                    str(task_event.get("status") or "unknown"),
                    self._to_db_bool(result.get("success")) if isinstance(result, dict) else None,
                    (
                        self._to_db_bool(verification.get("passed"))
                        if isinstance(verification, dict)
                        else None
                    ),
                    (
                        json.dumps(verification.get("checks") or [], ensure_ascii=False)
                        if isinstance(verification, dict)
                        else None
                    ),
                    str(task_event.get("error") or result.get("error") or "") or None,
                    now,
                ),
            )

    def get_task(self, task_id: str) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM document_tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
        if row is None:
            return None
        return {
            "task_id": row["task_id"],
            "session_id": row["session_id"],
            "status": row["status"],
            "task_event": self._decode(row["task_event_json"], {}),
            "task_snapshot": self._decode(row["task_snapshot_json"], None),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def get_task_snapshot(self, task_id: str) -> dict | None:
        task = self.get_task(task_id)
        return task["task_snapshot"] if task else None

    def add_feedback(
        self,
        *,
        task_id: str,
        session_id: str,
        category: str,
        helpful: bool | None,
        comment: str | None,
    ) -> dict:
        feedback_id = uuid4().hex
        created_at = self._now()
        with self._lock, self._connect() as connection:
            if not connection.execute(
                "SELECT 1 FROM document_tasks WHERE task_id = ?", (task_id,)
            ).fetchone():
                raise ValueError("任务不存在")
            connection.execute(
                """
                INSERT INTO task_feedback (
                    feedback_id, task_id, session_id, category, helpful, comment, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    feedback_id,
                    task_id,
                    session_id,
                    category,
                    self._to_db_bool(helpful),
                    comment,
                    created_at,
                ),
            )
        return {
            "feedback_id": feedback_id,
            "task_id": task_id,
            "session_id": session_id,
            "category": category,
            "helpful": helpful,
            "comment": comment,
            "created_at": created_at,
        }

    def get_quality(self, task_id: str) -> dict | None:
        with self._connect() as connection:
            assessment = connection.execute(
                "SELECT * FROM task_quality_assessments WHERE task_id = ?", (task_id,)
            ).fetchone()
            if assessment is None:
                return None
            feedback_rows = connection.execute(
                "SELECT * FROM task_feedback WHERE task_id = ? ORDER BY created_at DESC", (task_id,)
            ).fetchall()
        return {
            "task_id": task_id,
            "status": assessment["status"],
            "execution_success": self._from_db_bool(assessment["execution_success"]),
            "verification_passed": self._from_db_bool(assessment["verification_passed"]),
            "verification_checks": self._decode(assessment["verification_checks_json"], []),
            "error_message": assessment["error_message"],
            "updated_at": assessment["updated_at"],
            "feedback": [
                {
                    "feedback_id": row["feedback_id"],
                    "task_id": row["task_id"],
                    "session_id": row["session_id"],
                    "category": row["category"],
                    "helpful": self._from_db_bool(row["helpful"]),
                    "comment": row["comment"],
                    "created_at": row["created_at"],
                }
                for row in feedback_rows
            ],
        }

    @staticmethod
    def _to_db_bool(value: bool | None) -> int | None:
        return None if value is None else int(value)

    @staticmethod
    def _from_db_bool(value: int | None) -> bool | None:
        return None if value is None else bool(value)


_store: TaskQualityStore | None = None


def get_task_quality_store() -> TaskQualityStore:
    global _store
    if _store is None:
        _store = TaskQualityStore()
    return _store
