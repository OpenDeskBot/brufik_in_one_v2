"""Cron 定时任务 CRUD 与调度（东八区 / 北京时间）。"""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from croniter import croniter

from deskbot_server.dao import scheduled_task_mapper as mapper
from deskbot_server.db.models import ReminderDelivery, ScheduledTask, _new_id
from deskbot_server.db.transaction import transaction as db_transaction
from deskbot_server.service.device_identity_service import ensure_device_identity, require_device_id

_STATUS_ACTIVE = "active"
_STATUS_RUNNING = "running"
_STATUS_COMPLETED = "completed"
_STATUS_FAILED = "failed"
_STATUS_EXPIRED = "expired"

_TASK_ONCE = "once"
_TASK_RECURRING = "recurring"

CST = ZoneInfo("Asia/Shanghai")


def cst_now() -> datetime:
    return datetime.now(CST)


def format_cst(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=CST)
    return dt.astimezone(CST).strftime("%Y-%m-%d %H:%M:%S")


def normalize_cron_expr(expr: str) -> str:
    raw = " ".join(str(expr or "").strip().split())
    if len(raw) > 128 or len(raw.split()) != 5 or not croniter.is_valid(raw):
        raise ValueError("周期提醒请提供五段 Cron（分 时 日 月 周），不能含秒或年")
    return raw


def validate_task_kind(kind: str) -> str:
    k = str(kind or "").strip().lower()
    if k in ("once", "onetime", "one_time", "one-time", "一次性", "单次"):
        return _TASK_ONCE
    if k in ("recurring", "repeat", "cron", "周期", "周期性", "循环"):
        return _TASK_RECURRING
    raise ValueError("task_kind 须为 once（一次性）或 recurring（周期性）")


def _as_cst(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=CST)
    return dt.astimezone(CST)


def compute_next_run(cron_expr: str, *, base: datetime | None = None) -> datetime:
    expr = normalize_cron_expr(cron_expr)
    ref = _as_cst(base or cst_now())
    itr = croniter(expr, ref)
    nxt = itr.get_next(datetime)
    return _as_cst(nxt)


def _resolve_schedule_time(kind, expr, delay_minutes, delay_seconds, run_at):
    supplied = bool(expr) + (run_at is not None) + (delay_minutes is not None) + (delay_seconds is not None)
    if supplied != 1:
        raise ValueError("run_at、cron、delay_minutes、delay_seconds 必须且只能提供一个")
    if kind == _TASK_RECURRING:
        if not expr:
            raise ValueError("周期提醒必须提供五段 Cron，不支持相对延迟")
        normalized = normalize_cron_expr(expr)
        return normalized, compute_next_run(normalized)
    if expr:
        raise ValueError("一次性提醒请提供完整的 run_at 日期时间或相对延迟")
    if run_at is not None:
        try:
            if not isinstance(run_at, str) or len(run_at) < 16 or run_at[10] not in "T ":
                raise ValueError
            target = _as_cst(datetime.fromisoformat(run_at))
        except (ValueError, OverflowError):
            raise ValueError("一次性提醒需要完整日期和时间，如 2027-01-01 08:30:00") from None
        if target <= cst_now():
            raise ValueError("提醒时间已过，请指定未来的日期和时间")
        return "", target
    value = delay_minutes if delay_minutes is not None else delay_seconds
    if isinstance(value, bool):
        raise ValueError("提醒延迟必须是有效数字")
    try:
        seconds = float(value) * (60 if delay_minutes is not None else 1)
    except (TypeError, ValueError) as exc:
        raise ValueError("提醒延迟必须是有效数字") from exc
    if not math.isfinite(seconds) or not 0 < seconds <= 366 * 86400:
        raise ValueError("提醒延迟必须大于 0，且不超过一年")
    target = cst_now() + timedelta(seconds=seconds)
    return "", target


def _tool_delay(raw, keys):
    return next((raw[key] for key in keys if key in raw and raw[key] is not None), None)


def _validate_session(device_id: str, session_id: str | None, *, transaction=None) -> None:
    if session_id is None:
        return
    from deskbot_server.dao import device_session_mapper

    session = device_session_mapper.get_session(session_id, transaction=transaction)
    if session is None or session.device_id != device_id:
        raise ValueError("提醒关联的对话必须属于当前设备")


def create_scheduled_task(
    device_id: str,
    description: str,
    *,
    cron: str | None = None,
    cron_expr: str | None = None,
    run_at: str | None = None,
    task_kind: str = _TASK_ONCE,
    delay_minutes: float | None = None,
    delay_seconds: float | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    dev = str(device_id or "").strip()
    desc = str(description or "").strip()
    if not dev:
        raise ValueError("device_id 不能为空")
    if not desc:
        raise ValueError("任务描述不能为空")

    kind = validate_task_kind(task_kind)
    expr_raw = str(cron or cron_expr or "").strip()
    if len(desc) > 1000:
        raise ValueError("提醒内容不能超过 1000 字")
    expr, nxt = _resolve_schedule_time(kind, expr_raw, delay_minutes, delay_seconds, run_at)
    tolerance = timedelta(seconds=2 if delay_minutes is not None or delay_seconds is not None else 0)

    sid = str(session_id or "").strip() or None
    with db_transaction() as tx:
        ensure_device_identity(dev, transaction=tx)
        _validate_session(dev, sid, transaction=tx)
        existing = mapper.find_active(dev, desc, expr, kind, _sql_time(nxt-tolerance),
                                      _sql_time(nxt+tolerance), transaction=tx)
        if existing is not None:
            return {**_task_to_dict(existing), "deduped": True}
        uid = _new_id()
        mapper.create(uid, dev, desc, expr, kind, _sql_time(nxt), sid, _sql_time(cst_now()), transaction=tx)
        return {**_task_to_dict(mapper.get(uid, transaction=tx)), "deduped": False}


def get_scheduled_task(task_id: str, *, device_id: str | None = None) -> dict[str, Any] | None:
    device_id = require_device_id(device_id)
    tid = str(task_id or "").strip()
    if not tid:
        return None
    row = mapper.get_for_device(tid, device_id)
    if row is None or row.device_id != device_id:
        return None
    return _task_to_dict(row)


def list_scheduled_tasks_for_device(device_id: str, *, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
    dev = str(device_id or "").strip()
    if not dev:
        return []
    return [_task_to_dict(row) for row in mapper.list_for_device(dev, max(1, min(int(limit), 500)), max(0, int(offset)))]


def count_scheduled_tasks_for_device(device_id: str) -> int:
    dev = str(device_id or "").strip()
    return mapper.count_for_device(dev) if dev else 0


def update_scheduled_task(task_id: str, *, device_id: str | None = None, description: str | None = None,
                          cron: str | None = None, cron_expr: str | None = None, task_kind: str | None = None,
                          enabled: bool | None = None, session_id: str | None = None,
                          delay_minutes: float | None = None, delay_seconds: float | None = None, run_at: str | None = None, transaction=None):
    device_id = require_device_id(device_id)
    tid = str(task_id or "").strip()
    if not tid:
        raise ValueError("id 不能为空")
    with db_transaction(transaction) as tx:
        if transaction is None:
            tx.connection().exec_driver_sql("BEGIN IMMEDIATE")
        row = mapper.get_for_device(tid, device_id, transaction=tx)
        if row is None or row.device_id != device_id:
            return None
        if row.status == _STATUS_RUNNING:
            raise ValueError("提醒正在播报，请稍后再修改时间或暂停")
        if description is not None:
            if not isinstance(description, str) or not 1 <= len(description.strip()) <= 1000:
                raise ValueError("提醒内容需要 1～1000 字")
            row.description = description.strip()
        if enabled is not None and type(enabled) is not bool:
            raise ValueError("enabled 必须为布尔值")
        expr = str(cron or cron_expr or "").strip()
        changed = any(x is not None for x in (cron, cron_expr, delay_minutes, delay_seconds, run_at))
        if changed:
            kind = validate_task_kind(task_kind) if task_kind is not None else row.task_kind
            row.cron_expr, row.next_run_at = _resolve_schedule_time(kind, expr, delay_minutes, delay_seconds, run_at)
            row.task_kind = kind
            row.status = _STATUS_ACTIVE
            row.executed_at = row.result_summary = row.last_outcome = None
            row.enabled = True if enabled is None else enabled
        elif task_kind is not None and validate_task_kind(task_kind) != row.task_kind:
            raise ValueError("更改提醒类型时需要同时指定新的时间")
        if enabled is not None:
            if enabled and not row.enabled:
                if row.task_kind == _TASK_ONCE and (row.status != _STATUS_ACTIVE or _as_cst(row.next_run_at) <= cst_now()):
                    raise ValueError("原提醒时间已过或已结束，请重新指定时间")
                if row.task_kind == _TASK_RECURRING:
                    row.next_run_at = compute_next_run(row.cron_expr)
                row.status = _STATUS_ACTIVE
            row.enabled = enabled
        if changed or enabled is not None:
            _clear_delivery(tx, tid)
        if session_id is not None:
            row.session_id = session_id.strip() or None
            _validate_session(device_id, row.session_id, transaction=tx)
        _save_task(row, tx)
        return _task_to_dict(row)


def delete_scheduled_tasks_for_device(device_id: str, *, transaction=None) -> int:
    dev = str(device_id or "").strip()
    return mapper.delete_for_device(dev, transaction=transaction) if dev else 0


def delete_scheduled_task(task_id: str, *, device_id: str | None = None, transaction=None) -> bool:
    device_id = require_device_id(device_id)
    tid = str(task_id or "").strip()
    if not tid:
        return False
    with db_transaction(transaction) as tx:
        if transaction is None:
            tx.connection().exec_driver_sql("BEGIN IMMEDIATE")
        row = mapper.get_for_device(tid, device_id, transaction=tx)
        if row is None or row.device_id != device_id:
            return False
        if row.status == _STATUS_RUNNING:
            raise ValueError("正在播报，请稍后再删除")
        return mapper.delete_one(tid, device_id, transaction=tx) > 0


def execute_schedule_task_tool(
    raw: dict[str, Any], *, device_id: str, default_session_id: str | None = None
) -> dict[str, Any]:
    """LLM ``schedule_task`` 工具：增删改查。"""
    dev = str(device_id or "").strip()
    if not dev:
        raise ValueError("schedule_task 需要 device_id")
    action = str(raw.get("action") or raw.get("op") or "create").strip().lower()
    if action in ("create", "add", "new"):
        sid = str(raw.get("session_id") or default_session_id or "").strip() or None
        entry = create_scheduled_task(
            dev,
            str(raw.get("task") or raw.get("description") or raw.get("text") or "").strip(),
            cron=str(raw.get("cron") or raw.get("cron_expr") or "").strip() or None,
            task_kind=str(raw.get("task_kind") or raw.get("kind") or _TASK_ONCE),
            run_at=raw.get("run_at"),
            delay_minutes=_tool_delay(raw, ("delay_minutes", "minutes", "delay_minute", "minute")),
            delay_seconds=_tool_delay(raw, ("delay_seconds", "seconds", "second")),
            session_id=sid,
        )
        return {"tool": "schedule_task", "action": "create", "ok": True, **entry}
    if action in ("list", "ls", "query_all"):
        limit, offset = raw.get("limit", 100), raw.get("offset", 0)
        if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or offset < 0:
            raise ValueError("limit 需要 1～100 的整数，offset 需要非负整数")
        tasks = list_scheduled_tasks_for_device(dev, limit=limit, offset=offset)
        total = count_scheduled_tasks_for_device(dev)
        return {"tool": "schedule_task", "action": "list", "ok": True, "tasks": tasks,
                "count": len(tasks), "total": total, "offset": offset,
                "has_more": offset + len(tasks) < total}
    tid = str(raw.get("id") or raw.get("task_id") or "").strip()
    if action in ("get", "read", "query"):
        if not tid:
            raise ValueError("get 需要 id")
        row = get_scheduled_task(tid, device_id=dev)
        if row is None:
            raise ValueError(f"未找到任务 id={tid}")
        return {"tool": "schedule_task", "action": "get", "ok": True, "task": row}
    if action in ("update", "edit", "modify"):
        if not tid:
            raise ValueError("update 需要 id")
        row = update_scheduled_task(
            tid,
            device_id=dev,
            description=raw.get("task") or raw.get("description") or raw.get("text"),
            cron=str(raw.get("cron") or raw.get("cron_expr") or "").strip() or None,
            task_kind=raw.get("task_kind") or raw.get("kind"),
            enabled=raw.get("enabled") if "enabled" in raw else None,
            session_id=str(raw.get("session_id") or "").strip() or None if "session_id" in raw else None,
            run_at=raw.get("run_at"),
            delay_minutes=_tool_delay(raw, ("delay_minutes", "minutes", "delay_minute", "minute")),
            delay_seconds=_tool_delay(raw, ("delay_seconds", "seconds", "second")),
        )
        if row is None:
            raise ValueError(f"未找到任务 id={tid}")
        return {"tool": "schedule_task", "action": "update", "ok": True, **row}
    if action in ("delete", "remove", "del"):
        if not tid:
            raise ValueError("delete 需要 id")
        if not delete_scheduled_task(tid, device_id=dev):
            raise ValueError(f"未找到任务 id={tid}")
        return {"tool": "schedule_task", "action": "delete", "ok": True, "id": tid}
    raise ValueError(f"未知 action: {action!r}")


def expire_overdue_active_tasks(*, lookback_minutes: float = 5.0) -> int:
    """一次性任务超过回溯窗口未执行则标为失效；周期性任务跳到下一触发点。"""
    now = cst_now()
    cutoff = now - timedelta(minutes=max(1.0, float(lookback_minutes)))
    with db_transaction() as tx:
        tx.connection().exec_driver_sql("BEGIN IMMEDIATE")
        rows = mapper.pending(_sql_time(cutoff), None, 10000, transaction=tx)
        for row in rows:
            failed_this_run = (row.last_outcome == _STATUS_FAILED and row.executed_at is not None
                               and _as_cst(row.executed_at) >= _as_cst(row.next_run_at))
            if not failed_this_run:
                row.last_outcome = _STATUS_EXPIRED
                row.result_summary = "超过执行窗口未执行"
                row.executed_at = None
            if row.task_kind == _TASK_RECURRING:
                row.next_run_at = compute_next_run(row.cron_expr, base=now)
            else:
                row.status, row.enabled = row.last_outcome, False
            _clear_delivery(tx, row.id)
            _save_task(row, tx)
        return len(rows)


def claim_due_tasks(*, limit: int = 10, lookback_minutes: float = 5.0) -> list[dict[str, Any]]:
    now = cst_now()
    cutoff = now - timedelta(minutes=max(1.0, float(lookback_minutes)))
    with db_transaction() as tx:
        tx.connection().exec_driver_sql("BEGIN IMMEDIATE")
        mapper.recover_stale(_sql_time(now), transaction=tx)
        rows = mapper.eligible(_sql_time(now), _sql_time(cutoff), max(1, min(int(limit), 50)), transaction=tx)
        claimed = []
        for row in rows:
            if mapper.claim(row.id, transaction=tx):
                delivery = tx.get(ReminderDelivery, row.id)
                if delivery is None:
                    delivery = ReminderDelivery(task_id=row.id, attempts=0)
                    tx.add(delivery)
                delivery.token = _new_id()
                delivery.lease_until = (now + timedelta(seconds=90)).replace(tzinfo=None)
                delivery.next_retry_at = None
                row.status = _STATUS_RUNNING
                claimed.append({**_task_to_dict(row), "lease_token": delivery.token})
        return claimed


def _clear_delivery(tx, task_id):
    delivery = tx.get(ReminderDelivery, task_id)
    if delivery:
        tx.delete(delivery)


def retry_failed_delivery(task_id: str, reason: str, *, token=None, failed=True) -> None:
    with db_transaction() as tx:
        tx.connection().exec_driver_sql("BEGIN IMMEDIATE")
        delivery = tx.get(ReminderDelivery, task_id)
        row = mapper.get(task_id, transaction=tx)
        if not delivery or (token and delivery.token != token) or not row or row.status != _STATUS_RUNNING:
            return
        now = cst_now()
        delivery.attempts += 1
        delay = min(30, 2 ** min(delivery.attempts, 5))
        delivery.next_retry_at = (now + timedelta(seconds=delay)).replace(tzinfo=None)
        delivery.token = delivery.lease_until = None
        row.status = _STATUS_ACTIVE
        if failed:
            row.last_outcome, row.executed_at = _STATUS_FAILED, now
        if failed or not (row.last_outcome == _STATUS_FAILED and row.executed_at
                          and _as_cst(row.executed_at) >= _as_cst(row.next_run_at)):
            row.result_summary = reason[:500]
        _save_task(row, tx)


def finish_scheduled_task(task_id: str, *, ok: bool, summary: str | None = None, token=None) -> None:
    tid = str(task_id or "").strip()
    if not tid:
        return
    with db_transaction() as tx:
        tx.connection().exec_driver_sql("BEGIN IMMEDIATE")
        row = mapper.get(tid, transaction=tx)
        if token is not None:
            delivery = tx.get(ReminderDelivery, tid)
            if not delivery or delivery.token != token or not row or row.status != _STATUS_RUNNING:
                return
        _clear_delivery(tx, tid)
        if row is None:
            return
        now = cst_now()
        row.executed_at = now
        row.last_outcome = _STATUS_COMPLETED if ok else _STATUS_FAILED
        row.result_summary = (summary or "")[:4000] or None
        if row.task_kind == _TASK_RECURRING and row.enabled:
            row.status = _STATUS_ACTIVE
            row.next_run_at = compute_next_run(row.cron_expr, base=now)
        else:
            row.status = row.last_outcome
            row.enabled = False
        _save_task(row, tx)


def _sql_time(value):
    return _as_cst(value).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S.%f") if value is not None else None


def _save_task(row, tx):
    mapper.save(row.id, row.description, row.cron_expr, row.task_kind, bool(row.enabled), _sql_time(row.next_run_at),
                row.session_id, row.status, row.last_outcome, row.result_summary, _sql_time(row.executed_at), row.device_id, transaction=tx)


def _task_to_dict(row: ScheduledTask) -> dict[str, Any]:
    return {
        "id": row.id,
        "device_id": row.device_id,
        "description": row.description,
        "cron": row.cron_expr,
        "cron_expr": row.cron_expr,
        "task_kind": row.task_kind,
        "enabled": bool(row.enabled),
        "run_at": format_cst(row.next_run_at) if row.task_kind == _TASK_ONCE else None,
        "next_run_at": format_cst(row.next_run_at),
        "session_id": row.session_id,
        "status": row.status,
        "last_outcome": row.last_outcome,
        "result_summary": row.result_summary,
        "created_at": format_cst(row.created_at),
        "executed_at": format_cst(row.executed_at),
    }
