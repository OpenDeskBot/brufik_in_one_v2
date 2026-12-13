"""Durable reminders delivered by the connected external Agent, never local TTS."""

from __future__ import annotations

import asyncio
import contextlib
import logging

from deskbot_server.dao import scheduled_task_mapper as mapper
from deskbot_server.db.engine import default_db_path
from deskbot_server.schedule.lease import SchedulerLease
from deskbot_server.service.scheduled_task_service import (
    claim_due_tasks,
    expire_overdue_active_tasks,
    finish_scheduled_task,
    get_scheduled_task,
    retry_failed_delivery,
)

logger = logging.getLogger("deskbot-server")


async def _isolated_announcement(hub, entry, item, current):
    """Never forward the mic or camera for a reminder-only connection."""
    from deskbot_server.service.moss_live_service import FlecketBridge, MossReminderBridge

    link = entry.link
    did = item["device_id"]
    provider = entry.conversation_provider
    if provider not in {"flecket", "moss-live"} or link.reload or link.claim_code:
        return {"ok": False, "error": "等待设备连接和绑定"}
    if current and not current._greeting_idle():
        return {"ok": False, "error": "设备正在交互"}
    if not current and link.enabled:
        return {"ok": False, "error": "等待会话就绪"}
    cls = FlecketBridge if provider == "flecket" else MossReminderBridge
    bridge = cls(hub, did, entry.ws)
    if current:
        current._reminder_pending = True

    async def play():
        if not bridge.agent_preferences.reminders:
            return {"ok": False, "error": "定时提醒已关闭"}
        if provider == "moss-live":
            bridge.client.output_only = True
        await bridge.client.start()
        bridge.ready = True
        if provider == "flecket":
            bridge._spawn(bridge._receive())
        return await bridge.announce(item["description"], task_id=item["id"], scheduled_at=item["next_run_at"])

    job = asyncio.create_task(play())
    try:
        while not job.done():
            if (not link.connected() or link.stop.is_set() or link.reload or link.claim_code
                    or entry.conversation_session is not current or bridge.failed
                    or (current and (current.closed or current._speech_active or current.runs))
                    or (link.media.task and not link.media.task.done())):
                return {"ok": False, "error": "设备状态已变化，稍后重试"}
            await asyncio.wait([job], timeout=.1)
        return job.result()
    finally:
        if current:
            current._reminder_pending = False
        job.cancel()
        await asyncio.gather(job, return_exceptions=True)
        await bridge.close()


async def deliver_reminder(hub, item):
    did = item["device_id"]
    entry = hub._devices.get(did)
    if entry is None or not getattr(entry, "online", True):
        return {"ok": False, "error": "设备离线"}
    session = entry.conversation_session
    link = getattr(entry, "link", None)
    if link and (link.claim_code or not link.connected() or link.reload or link.stop.is_set()):
        return {"ok": False, "error": "等待设备连接和绑定"}
    if link and link.media.task and not link.media.task.done():
        return {"ok": False, "error": "正在播放媒体"}
    if session and not getattr(getattr(session, "agent_preferences", None), "reminders", True):
        return {"ok": False, "error": "定时提醒已关闭"}
    announce = getattr(session, "announce", None)
    if callable(announce):
        return await announce(item["description"], task_id=item["id"], scheduled_at=item["next_run_at"])
    if not link:
        return {"ok": False, "error": "设备未连接"}
    return await _isolated_announcement(hub, entry, item, session)


class ExternalReminderScheduler:
    def __init__(self, hub, *, interval=1, lookback_minutes=5):
        self.hub = hub
        self.interval = max(1, min(float(interval), 60))
        self.lookback_minutes = lookback_minutes
        self._stop = asyncio.Event()
        self._task = None
        self._workers = set()
        self._devices = set()
        self._lease = None

    def start(self):
        if self._task and not self._task.done():
            return
        self._lease = SchedulerLease(default_db_path().with_name(".scheduler.lock"))
        self._lease.acquire()
        mapper.recover_running()
        self._stop.clear()
        self._task = asyncio.create_task(self._loop())

    async def _loop(self):
        while not self._stop.is_set():
            try:
                await self.tick()
            except Exception:
                logger.exception("[external-reminders] poll failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop.wait(), self.interval)

    async def tick(self):
        await asyncio.to_thread(expire_overdue_active_tasks, lookback_minutes=self.lookback_minutes)
        tasks = await asyncio.to_thread(claim_due_tasks, limit=10, lookback_minutes=self.lookback_minutes)
        for item in tasks:
            if item["device_id"] in self._devices:
                await asyncio.to_thread(retry_failed_delivery, item["id"], "等待前一条提醒播放结束",
                                        token=item["lease_token"], failed=False)
                continue
            self._devices.add(item["device_id"])
            task = asyncio.create_task(self._deliver(item))
            self._workers.add(task)
            task.add_done_callback(self._workers.discard)

    async def preview(self, item):
        """A separate occurrence. Never claim, finish or re-arm the saved task."""
        import uuid

        did = item["device_id"]
        if did in self._devices or item["status"] == "running":
            return {"ok": False, "error": "已有提醒正在播报"}
        self._devices.add(did)
        try:
            preview = dict(item, id="preview-" + uuid.uuid4().hex, next_run_at=None)
            async with asyncio.timeout(65):
                return await deliver_reminder(self.hub, preview)
        except Exception:
            return {"ok": False, "error": "试播未完成，请检查设备连接和语音服务"}
        finally:
            self._devices.discard(did)

    async def _deliver(self, item):
        did, task_id = item["device_id"], item["id"]
        token = item["lease_token"]

        async def retry(reason, *, failed=False):
            await asyncio.to_thread(retry_failed_delivery, task_id, reason, token=token, failed=failed)

        try:
            current = await asyncio.to_thread(get_scheduled_task, task_id, device_id=did)
            if current is None or not current["enabled"] or current["status"] != "running":
                return
            async with asyncio.timeout(65):
                result = await deliver_reminder(self.hub, current)
            if result.get("ok"):
                await asyncio.to_thread(finish_scheduled_task, task_id, ok=True, token=token,
                                        summary="设备已确认播完提醒")
            else:
                reason = str(result.get("error") or result.get("status") or "未播完")
                await retry("提醒延后：" + reason, failed=result.get("status") == "failed")
        except asyncio.CancelledError:
            await retry("服务停止，等待重新播报")
            raise
        except TimeoutError:
            await retry("播报超时，等待重试", failed=True)
        except Exception as exc:
            logger.warning("[external-reminders] delivery failed task_id=%s kind=%s", task_id, type(exc).__name__)
            await retry("外部会话暂不可用，等待重试", failed=True)
        finally:
            self._devices.discard(did)

    async def aclose(self):
        self._stop.set()
        if self._task:
            await self._task
            self._task = None
        workers = list(self._workers)
        if workers:
            _, pending = await asyncio.wait(workers, timeout=5)
            for task in pending:
                task.cancel()
            await asyncio.gather(*workers, return_exceptions=True)
        if self._lease:
            self._lease.close()
            self._lease = None
