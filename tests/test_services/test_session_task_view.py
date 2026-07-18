from apps.api.app.services.session_task_view import (
    build_session_tasks,
    clear_active_task,
    get_active_task,
    get_all_active_tasks,
    update_active_task,
)
from packages.schemas.conversation import Message, Session


def test_pending_chat_file_write_is_visible_from_its_persisted_task_event():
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
                },
                "task_event": {
                    "task_id": "write-task",
                    "status": "awaiting_confirm",
                    "runtime_mode": "document",
                    "artifact_kind": "pptx",
                    "steps": [{"label": "等待写入确认", "status": "active"}],
                },
            },
        )
    )

    tasks = build_session_tasks(session)

    assert tasks[0]["status"] == "awaiting_confirm"
    assert tasks[0]["task_id"] == "write-task"
    assert tasks[0]["artifact_kind"] == "pptx"
    assert tasks[0]["steps"][0]["label"] == "等待写入确认"


def test_session_task_view_does_not_infer_a_task_from_tool_output():
    session = Session(title="测试", model="test")
    session.messages.append(
        Message(
            role="tool",
            content='{"file_path":"/tmp/report.docx","title":"报告","format":"docx"}',
        )
    )

    assert build_session_tasks(session) == []


def test_real_task_event_suppresses_duplicate_tool_output_fallback():
    session = Session(title="测试", model="test")
    session.messages.extend(
        [
            Message(
                role="tool",
                content='{"file_path":"/tmp/report.docx","title":"报告","format":"docx"}',
            ),
            Message(
                role="assistant",
                content="文件已生成并保存。",
                metadata={
                    "task_event": {
                        "task_id": "task-report",
                        "status": "done",
                        "runtime_mode": "document",
                        "execution_path": "direct_chat_tool",
                        "result": {
                            "success": True,
                            "output_files": [
                                {
                                    "title": "报告",
                                    "file_path": "/tmp/report.docx",
                                    "output_format": "docx",
                                }
                            ],
                        },
                    }
                },
            ),
        ]
    )

    tasks = build_session_tasks(session)

    assert len(tasks) == 1
    assert tasks[0]["task_id"] == "task-report"


def test_real_task_event_suppresses_legacy_office_fallback():
    session = Session(title="测试", model="test")
    session.messages.extend(
        [
            Message(
                role="assistant",
                content="旧式 Office 结果",
                metadata={
                    "processing_mode": "evidence_docx",
                    "content_focus": "overview",
                    "output_files": [
                        {
                            "title": "旧报告",
                            "file_path": "/tmp/legacy.docx",
                            "output_format": "docx",
                        }
                    ],
                },
            ),
            Message(
                role="assistant",
                content="真实任务结果",
                metadata={
                    "task_event": {
                        "task_id": "task-real",
                        "status": "done",
                        "runtime_mode": "document",
                        "execution_path": "research_then_document",
                        "result": {
                            "success": True,
                            "output_files": [
                                {
                                    "title": "新报告",
                                    "file_path": "/tmp/real.docx",
                                    "output_format": "docx",
                                }
                            ],
                        },
                    }
                },
            ),
        ]
    )

    tasks = build_session_tasks(session)

    assert len(tasks) == 1
    assert tasks[0]["task_id"] == "task-real"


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
