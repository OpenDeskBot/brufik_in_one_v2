from __future__ import annotations

import tempfile
from datetime import timedelta
from pathlib import Path

import pytest


@pytest.fixture()
def temp_db(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "test.db"
        monkeypatch.setenv("DESKBOT_DB_PATH", str(db_path))
        from deskbot_server.db import init_database
        from deskbot_server.db.engine import init_engine, reset_engine

        reset_engine()
        init_engine(db_path)
        init_database()
        yield db_path


def test_normalize_cron_and_next_run():
    from deskbot_server.service.scheduled_task_service import compute_next_run, normalize_cron_expr

    assert normalize_cron_expr("0 9 * * *") == "0 9 * * *"
    nxt = compute_next_run("0 9 * * *")
    assert nxt.hour == 9
    assert nxt.minute == 0


@pytest.mark.parametrize("expr", ["0 49 15 6 12", "0 44 15 12 6 2026", "01 9 13 12 2028"])
def test_invalid_schedule_is_not_silently_reinterpreted(expr):
    from deskbot_server.service.scheduled_task_service import normalize_cron_expr

    with pytest.raises(ValueError):
        normalize_cron_expr(expr)


def test_create_list_delete_cron_task(temp_db):
    from deskbot_server.service.scheduled_task_service import (
        create_scheduled_task,
        delete_scheduled_task,
        execute_schedule_task_tool,
        list_scheduled_tasks_for_device,
    )

    row = create_scheduled_task("deskbot_test", "提醒主人喝水", cron="0 9 * * *", task_kind="recurring")
    assert row["device_id"] == "deskbot_test"
    assert row["cron_expr"] == "0 9 * * *"
    assert row["task_kind"] == "recurring"
    assert row["status"] == "active"

    listed = execute_schedule_task_tool({"action": "list"}, device_id="deskbot_test")
    assert listed["ok"] is True
    assert listed["count"] == 1

    tasks = list_scheduled_tasks_for_device("deskbot_test")
    assert tasks[0]["id"] == row["id"]

    assert delete_scheduled_task(row["id"], device_id="deskbot_test")
    assert list_scheduled_tasks_for_device("deskbot_test") == []


def test_create_task_is_idempotent_for_same_normalized_fields(temp_db):
    from deskbot_server.service.scheduled_task_service import create_scheduled_task, list_scheduled_tasks_for_device

    first = create_scheduled_task(
        "deskbot_test", "提醒主人喝水", cron="0 9 * * *", task_kind="recurring"
    )
    repeated = create_scheduled_task(
        "deskbot_test", "提醒主人喝水", cron="  0   9  * * * ", task_kind="recurring"
    )

    assert first["deduped"] is False
    assert repeated["deduped"] is True
    assert repeated["id"] == first["id"]
    assert len(list_scheduled_tasks_for_device("deskbot_test")) == 1


def test_schedule_task_crud_via_tool(temp_db):
    import asyncio

    from deskbot_server.service.application.llm_tool_runner import execute_llm_tools
    from deskbot_server.service.scheduled_task_service import get_scheduled_task
    from deskbot_server.service.session_service import create_session

    sid = create_session("deskbot_a")["session_id"]

    created = asyncio.run(
        execute_llm_tools(
            [
                {
                    "tool": "schedule_task",
                    "action": "create",
                    "task": "十分钟后提醒开会",
                    "delay_minutes": 10,
                    "task_kind": "once",
                }
            ],
            device_id="deskbot_a",
            session_id=sid,
        )
    )
    assert created[0]["ok"] is True
    tid = created[0]["id"]
    assert created[0]["task_kind"] == "once"
    assert created[0]["session_id"] == sid

    got = asyncio.run(execute_llm_tools([{"tool": "schedule_task", "action": "get", "id": tid}], device_id="deskbot_a"))
    assert got[0]["task"]["id"] == tid

    updated = asyncio.run(
        execute_llm_tools(
            [{"tool": "schedule_task", "action": "update", "id": tid, "task": "提醒喝水"}], device_id="deskbot_a"
        )
    )
    assert updated[0]["ok"] is True
    assert updated[0]["description"] == "提醒喝水"

    deleted = asyncio.run(
        execute_llm_tools([{"tool": "schedule_task", "action": "delete", "id": tid}], device_id="deskbot_a")
    )
    assert deleted[0]["ok"] is True
    assert get_scheduled_task(tid, device_id="deskbot_a") is None


def test_claim_due_tasks_lookback_window(temp_db):
    from deskbot_server.db.engine import get_session
    from deskbot_server.db.models import ScheduledTask, _new_id
    from deskbot_server.service.device_identity_service import ensure_device_identity
    from deskbot_server.service.scheduled_task_service import claim_due_tasks, cst_now, expire_overdue_active_tasks

    ensure_device_identity("deskbot_a")
    now = cst_now()
    session = get_session()
    session.add(
        ScheduledTask(
            id=_new_id(),
            device_id="deskbot_a",
            description="刚到期",
            cron_expr="0 9 * * *",
            task_kind="once",
            enabled=True,
            next_run_at=now - timedelta(minutes=2),
            status="active",
        )
    )
    session.add(
        ScheduledTask(
            id=_new_id(),
            device_id="deskbot_a",
            description="太久以前",
            cron_expr="0 9 * * *",
            task_kind="once",
            enabled=True,
            next_run_at=now - timedelta(minutes=10),
            status="active",
        )
    )
    session.commit()

    expired = expire_overdue_active_tasks(lookback_minutes=5)
    assert expired == 1

    claimed = claim_due_tasks(lookback_minutes=5)
    assert len(claimed) == 1
    assert claimed[0]["description"] == "刚到期"


def test_scheduled_reminder_tts_helpers():
    from deskbot_server.service.application.chat_flow import (
        _scheduled_reminder_tts,
        _scheduled_task_description,
        _scheduled_tts_looks_like_meta_report,
    )

    desc = _scheduled_task_description("[系统定时任务] 请向主人朗声提醒并执行以下任务：提醒喝水")
    assert desc == "提醒喝水"
    assert _scheduled_reminder_tts("提醒喝水") == "主人，该喝水啦。"
    assert _scheduled_tts_looks_like_meta_report("提醒已发送，小明记得喝水哦。")
    assert not _scheduled_tts_looks_like_meta_report("该喝水啦")


def test_finish_recurring_reschedules(temp_db):
    from deskbot_server.db.engine import get_session
    from deskbot_server.db.models import ScheduledTask, _new_id
    from deskbot_server.service.device_identity_service import ensure_device_identity
    from deskbot_server.service.scheduled_task_service import cst_now, finish_scheduled_task, get_scheduled_task

    ensure_device_identity("deskbot_a")
    tid = _new_id()
    now = cst_now()
    session = get_session()
    session.add(
        ScheduledTask(
            id=tid,
            device_id="deskbot_a",
            description="每日提醒",
            cron_expr="0 9 * * *",
            task_kind="recurring",
            enabled=True,
            next_run_at=now,
            status="running",
        )
    )
    session.commit()
    finish_scheduled_task(tid, ok=True, summary="完成")
    row = get_scheduled_task(tid, device_id="deskbot_a")
    assert row is not None
    assert row["status"] == "active"
    assert row["enabled"] is True


@pytest.mark.parametrize("kind", ["once", "recurring"])
@pytest.mark.parametrize("delivery_failed", [True, False])
def test_missed_window_distinguishes_delivery_failure_from_expiry(temp_db, monkeypatch, kind, delivery_failed):
    from deskbot_server.service import scheduled_task_service as tasks

    now = tasks.cst_now().replace(second=0, microsecond=0)
    monkeypatch.setattr(tasks, "cst_now", lambda: now)
    task = tasks.create_scheduled_task("robot", "喝水", task_kind=kind, **({"delay_seconds": 60} if kind == "once" else {"cron": "* * * * *"}))
    now += timedelta(minutes=1)
    if delivery_failed:
        assert tasks.claim_due_tasks()[0]["id"] == task["id"]
        tasks.retry_failed_delivery(task["id"], "未收到播放回执")
        assert tasks.get_scheduled_task(task["id"], device_id="robot")["status"] == "active"
    now += timedelta(minutes=6)
    assert tasks.expire_overdue_active_tasks() == 1
    row = tasks.get_scheduled_task(task["id"], device_id="robot")
    expected = "failed" if delivery_failed else "expired"
    assert row["last_outcome"] == expected
    assert row["enabled"] == (kind == "recurring")
    assert row["status"] == ("active" if kind == "recurring" else expected)
    if kind == "recurring":
        assert row["next_run_at"] > tasks.format_cst(now)
        now += timedelta(minutes=10)
        assert tasks.expire_overdue_active_tasks() == 1
        assert tasks.get_scheduled_task(task["id"], device_id="robot")["last_outcome"] == "expired"
