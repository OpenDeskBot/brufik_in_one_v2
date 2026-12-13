"""Session-scoped tool work. Acceptance and physical completion are distinct."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections import deque

from deskbot_server.model.system_event import SystemEvent

logger = logging.getLogger("deskbot-server")


def result_data(name, action, result):
    """Only send fields intended for speech. Never forward raw SDK errors, profiles or credentials."""
    data = {"tool": name, "action": action}
    if not result.get("ok"):
        data["status"] = "timeout" if result.get("status") in {"timeout", "unconfirmed"} else "failed"
    elif name.startswith("register_"):
        data["registered"] = True
        data["linked"] = result.get("memory_status") != "pending"
    elif name == "miot" and action == "sync":
        data.update({k: result[k] for k in ("device_count", "scene_count") if type(result.get(k)) is int})
    elif name == "miot" and action == "props":
        values = []
        for row in (result.get("properties") or [])[:1]:
            if isinstance(row, dict) and isinstance(row.get("value"), (bool, str, int, float)):
                key = row.get("key") or row.get("type_name") or row.get("description")
                if key:
                    values.append({"key": str(key)[:40], "value": str(row["value"])[:64]})
        if values:
            data["properties"] = values
        else:
            data["status"] = "unconfirmed"
    return data


class BackgroundTools:
    """Bounded per-connection workers, with ordered writes and a single speech queue."""

    def __init__(self, bridge):
        self.bridge = bridge
        self.workers = set()
        self.locks = {}
        self.lanes = {}
        self.timeout = 15
        self.latest = {}
        self.events = deque(maxlen=16)
        self.dispatcher = None
        self.closed = False

    def connected(self):
        bridge = self.bridge
        return (
            not self.closed
            and not bridge.failed
            and not bridge.client.memory_invalidated
            and bridge._current(bridge.client._input_generation)
        )

    async def wait_for_writes(self, lane):
        """Read after a write must not report the previous volume or appliance state."""
        pending = [task for task, category in self.lanes.items() if category == lane]
        if pending:
            _, unfinished = await asyncio.wait(pending, timeout=self.timeout)
            if unfinished:
                raise TimeoutError

    def submit(self, name, run, *, speak, action="", lane=None, replace=None, report_success=False):
        if not self.connected():
            return {"ok": False, "status": "cancelled", "error": "设备连接已变更"}
        if len(self.workers) >= 12:
            return {"ok": False, "status": "busy", "error": "设备任务较多，请稍后再试"}
        job = uuid.uuid4().hex
        if replace:
            self.latest[replace] = job
            self.events = deque((x for x in self.events if x[0] != replace), maxlen=16)
        started = time.monotonic()

        async def work():
            # Each lane is a fixed category, never a user-supplied device name.
            lock = self.locks.setdefault(lane, asyncio.Lock()) if lane else asyncio.Lock()
            status = "cancelled"
            try:
                async with asyncio.timeout(self.timeout):
                    await lock.acquire()
                try:
                    if not self.connected() or (replace and self.latest.get(replace) != job):
                        return
                    remaining = self.timeout - (time.monotonic() - started)
                    if remaining <= 0:
                        raise TimeoutError
                    # A blocking SDK call keeps its lane until it actually exits.
                    # Timing out the wait must not let a subsequent write overtake it.
                    task = asyncio.create_task(run())
                    try:
                        done, _ = await asyncio.wait([task], timeout=remaining)
                        if not done:
                            status = "timeout"
                            if speak and (not replace or self.latest.get(replace) == job):
                                self.notify(name, action, {"ok": False, "status": status}, job, replace)
                            if name == "miot":
                                await asyncio.gather(task, return_exceptions=True)
                            return
                        result = task.result()
                    finally:
                        if not task.done():
                            task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                finally:
                    lock.release()
                if result.get("status") == "cancelled":
                    return
                status = "completed" if result.get("ok") else "failed"
                if result.get("status") in {"timeout", "unconfirmed"}:
                    status = "timeout"
                if (
                    speak
                    and (report_success or not result.get("ok"))
                    and (not replace or self.latest.get(replace) == job)
                ):
                    self.notify(name, action, result, job, replace)
            except Exception as exc:
                status = "timeout" if isinstance(exc, TimeoutError) else "failed"
                if speak and (not replace or self.latest.get(replace) == job):
                    self.notify(name, action, {"ok": False, "status": status}, job, replace)
            finally:
                if replace and self.latest.get(replace) == job:
                    self.latest.pop(replace, None)
                logger.info(
                    "[tool result] job=%s tool=%s action=%s status=%s elapsed_ms=%.1f",
                    job,
                    name,
                    action,
                    status,
                    (time.monotonic() - started) * 1000,
                )

        worker = asyncio.create_task(work())
        self.workers.add(worker)
        self.lanes[worker] = lane
        worker.add_done_callback(self.workers.discard)
        worker.add_done_callback(self.lanes.pop)
        return {"ok": True, "status": "accepted", "job_id": job, "speak": speak}

    def notify(self, name, action, result, job=None, replace=None):
        if not self.connected():
            return
        data = result_data(name, action, result)
        kind = "tool_completed" if result.get("ok") and "status" not in data else "tool_failed"
        event = SystemEvent.create(kind, "tool-" + (job or uuid.uuid4().hex), "tools", data, ttl_seconds=30)
        self.events.append((replace, event))
        if not self.dispatcher or self.dispatcher.done():
            self.dispatcher = asyncio.create_task(self._dispatch())

    async def _dispatch(self):
        bridge = self.bridge
        while self.events and self.connected():
            _, event = self.events[0]
            if not event.valid():
                self.events.popleft()
                continue
            if (
                not bridge._greeting_idle()
                or bridge.media.can_stop
                or bridge._motion_tasks
                or any(t[2] > time.monotonic() for t in bridge._plans.values())
                or any(t["expires"] > time.monotonic() for t in bridge._media_plans.values())
            ):
                await asyncio.sleep(0.1)
                continue
            self.events.popleft()
            try:
                # Never retry a spoken result after interruption.
                await bridge._announce_event(event, timeout=20)
            except Exception as exc:
                logger.warning("[tool result] notification error kind=%s", type(exc).__name__)

    async def close(self):
        self.closed = True
        self.events.clear()
        tasks = list(self.workers)
        if self.dispatcher:
            tasks.append(self.dispatcher)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
