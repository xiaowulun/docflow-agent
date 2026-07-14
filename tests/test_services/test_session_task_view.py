from apps.api.app.services.session_task_view import (
    build_session_tasks,
    update_active_task,
    get_active_task,
    clear_active_task,
    get_all_active_tasks,
)
from packages.schemas.conversation import Message, Session


def test_pending_chat_file_write_is_visible_as_a_task():
    session = Session(title="测试", model="test")
    session.messages.append(
        Message(
            role="assistant",
            content="等待确认",
            metadata={
                "pending_file_write": {
                    "tool_calls": [
                        {
                            "name": "create_presentation_from_outline",
                            "arguments": {"title": "项目汇报"},
                        }
                    ]
                }
            },
        )
    )

    tasks = build_session_tasks(session)

    assert tasks[0]["status"] == "awaiting_confirm"
    assert tasks[0]["artifact_kind"] == "pptx"
    assert tasks[0]["steps"][1]["label"] == "等待写入确认"


def test_update_active_task_stores_task_state():
    """测试更新活跃任务状态"""
    task_id = "test-task-123"
    task_event = {
        "task_id": task_id,
        "status": "executing",
        "progress_percent": 50,
        "current_tool": "create_pptx",
    }

    update_active_task(task_id, task_event)

    result = get_active_task(task_id)
    assert result is not None
    assert result["task_id"] == task_id
    assert result["status"] == "executing"
    assert result["progress_percent"] == 50
    assert "updated_at" in result

    # 清理
    clear_active_task(task_id)


def test_get_active_task_returns_none_for_missing_task():
    """测试获取不存在的任务返回 None"""
    result = get_active_task("nonexistent-task")
    assert result is None


def test_clear_active_task_removes_task():
    """测试清除活跃任务"""
    task_id = "test-task-456"
    task_event = {
        "task_id": task_id,
        "status": "done",
    }

    update_active_task(task_id, task_event)
    assert get_active_task(task_id) is not None

    clear_active_task(task_id)
    assert get_active_task(task_id) is None


def test_get_all_active_tasks_returns_all_tasks():
    """测试获取所有活跃任务"""
    # 清理之前的状态
    for task in get_all_active_tasks().values():
        clear_active_task(task["task_id"])

    # 添加多个任务
    update_active_task("task-1", {"task_id": "task-1", "status": "executing"})
    update_active_task("task-2", {"task_id": "task-2", "status": "analyzing"})

    all_tasks = get_all_active_tasks()
    assert len(all_tasks) == 2
    assert "task-1" in all_tasks
    assert "task-2" in all_tasks

    # 清理
    clear_active_task("task-1")
    clear_active_task("task-2")


def test_update_active_task_overwrites_existing_task():
    """测试更新活跃任务会覆盖现有状态"""
    task_id = "test-task-789"

    # 第一次更新
    update_active_task(task_id, {"task_id": task_id, "status": "executing", "progress_percent": 30})
    result1 = get_active_task(task_id)
    assert result1["progress_percent"] == 30

    # 第二次更新
    update_active_task(task_id, {"task_id": task_id, "status": "executing", "progress_percent": 60})
    result2 = get_active_task(task_id)
    assert result2["progress_percent"] == 60

    # 清理
    clear_active_task(task_id)
