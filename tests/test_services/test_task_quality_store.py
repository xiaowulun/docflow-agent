from apps.api.app.services.task_quality_store import TaskQualityStore


def test_task_event_is_persisted_with_quality_assessment(tmp_path):
    store = TaskQualityStore(database_path=tmp_path / "quality.db")
    event = {
        "task_id": "task-1",
        "status": "done",
        "runtime_mode": "document",
        "task_snapshot": {"task": {"task_id": "task-1", "status": "done"}},
        "result": {
            "success": True,
            "verification": {
                "passed": True,
                "checks": [{"name": "document_quality", "passed": True, "detail": "ok"}],
            },
        },
    }

    store.upsert_task_event(event, session_id="session-1")

    record = store.get_task("task-1")
    assert record is not None
    assert record["session_id"] == "session-1"
    assert record["status"] == "done"
    assert record["task_snapshot"] == event["task_snapshot"]

    quality = store.get_quality("task-1")
    assert quality is not None
    assert quality["execution_success"] is True
    assert quality["verification_passed"] is True
    assert quality["verification_checks"] == event["result"]["verification"]["checks"]


def test_feedback_is_linked_to_task_and_available_from_quality_view(tmp_path):
    store = TaskQualityStore(database_path=tmp_path / "quality.db")
    store.upsert_task_event(
        {"task_id": "task-1", "status": "done", "result": {"success": True}},
        session_id="session-1",
    )

    feedback = store.add_feedback(
        task_id="task-1",
        session_id="session-1",
        category="formatting",
        helpful=False,
        comment="第二页的标题太长。",
    )

    assert feedback["task_id"] == "task-1"
    quality = store.get_quality("task-1")
    assert quality is not None
    assert quality["feedback"][0]["category"] == "formatting"
    assert quality["feedback"][0]["comment"] == "第二页的标题太长。"


def test_task_snapshot_can_be_read_after_store_reopens(tmp_path):
    database_path = tmp_path / "quality.db"
    snapshot = {"task": {"task_id": "task-1", "status": "awaiting_confirm"}}

    TaskQualityStore(database_path=database_path).upsert_task_event(
        {"task_id": "task-1", "status": "awaiting_confirm", "task_snapshot": snapshot},
        session_id="session-1",
    )

    restored = TaskQualityStore(database_path=database_path).get_task_snapshot("task-1")

    assert restored == snapshot
