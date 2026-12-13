"""Per-connection bounded transcript buffer. No ASR, disk or model waits on the context path."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict
from contextlib import suppress
from datetime import datetime

from deskbot_server.model.memory import MEMORY_TZ, MemoryEpochChanged, now_iso
from deskbot_server.service import memory_service as memory
from deskbot_server.service.memory_consolidation import EXPLICIT, consolidate, eligible

logger = logging.getLogger("deskbot-server")


class MemorySession:
    def __init__(self, device_id, *, enabled=True, auto=True, sensitive=False):
        self.device_id = device_id
        self.enabled = enabled
        self.auto = auto
        self.sensitive = sensitive
        self.epoch = None
        self.worker = None
        self.invalidated = False
        self.closing = False
        self.current_turn = None
        self.question = ""
        self.observations = OrderedDict()
        self.pending = OrderedDict()
        self.ready = asyncio.Event()
        self.last_activity = 0
        self.dirty = False

    async def start(self):
        if not self.enabled:
            return
        try:
            self.epoch = await asyncio.to_thread(memory.preload, self.device_id)
        except Exception:
            self.enabled = False
            logger.warning("[memory] 预加载失败，本次会话不使用记忆")
            return
        self.worker = asyncio.create_task(self._run())

    def begin_turn(self, turn_id):
        self.current_turn = turn_id
        self.question = ""

    def _trim(self):
        cutoff = time.monotonic() - 600
        for key in list(self.pending):
            if self.pending[key]["time"] < cutoff or len(self.pending) > 20:
                self.pending.pop(key)
        while len(self.observations) > 24:
            self.observations.popitem(last=False)
        if time.time() - self.last_activity > 600:
            self.question = ""

    def observe(self, turn_id, observation):
        if not self.enabled or self.invalidated or not turn_id:
            return
        # Late confirmation may race the first pending event for this turn.
        previous = self.observations.get(turn_id, {})
        if previous.get("speaker", {}).get("state") == "found" and observation.get("speaker", {}).get("state") == "pending":
            return
        self.observations[turn_id] = observation
        self._trim()
        person = memory.resolve_speaker(self.device_id, observation, expected_epoch=self.epoch)
        if person:
            self._assign(turn_id, person["id"])
        self.ready.set()

    def _assign(self, turn_id, pid):
        for row in self.pending.values():
            if row["turn"] == turn_id and not row["pid"]:
                row["pid"] = pid

    async def attribute_enrollment(self, person_id, turn_id):
        if turn_id and self.current_turn == turn_id:
            self._assign(turn_id, person_id)
            self.ready.set()

    def offer(self, action, data):
        if not self.enabled or self.invalidated or self.closing:
            return
        if action not in ("input.transcript.done", "output.transcript.done", "memory.playback"):
            return
        self.last_activity = time.time()
        self.dirty = True
        self.ready.set()
        turn = data.get("turn_id")
        text = data.get("text")
        if (
            action != "input.transcript.done"
            or not turn
            or not isinstance(text, str)
            or data.get("status") == "transcription_failed"
        ):
            return
        if turn == self.current_turn and not memory.SECRET.search(text):
            self.question = text[:300]
        if not eligible(text, self.sensitive) or (not self.auto and not EXPLICIT.match(text)):
            return
        try:
            observed = datetime.fromisoformat(data.get("occurred_at") or now_iso()).astimezone(MEMORY_TZ)
        except (TypeError, ValueError):
            return
        p = memory.resolve_speaker(self.device_id, self.observations.get(turn, {}), expected_epoch=self.epoch)
        self.pending[(turn, data.get("item_id") or turn)] = dict(
            turn=turn,
            text=text,
            time=time.monotonic(),
            pid=p["id"] if p else None,
            observed_at=observed.isoformat(timespec="milliseconds"),
        )
        self._trim()

    async def prepare(self, turn_id, observation, *, budget=300):
        self.observe(turn_id, observation)
        return await self.context(turn_id, observation, budget=budget)

    async def context(self, turn_id, observation, *, budget=300):
        if not self.enabled or self.invalidated or self.closing:
            return ""
        self._trim()
        return memory.person_context(
            self.device_id,
            observation,
            budget=budget,
            expected_epoch=self.epoch,
            question=self.question if self.current_turn == turn_id else "",
            sensitive=self.sensitive,
        )

    async def speaker_for_tool(self, turn_id):
        if not self.enabled or self.invalidated or self.current_turn != turn_id:
            return None
        return memory.resolve_speaker(self.device_id, self.observations.get(turn_id, {}), expected_epoch=self.epoch)

    async def _drain(self, force=False):
        self._trim()
        if self.dirty:
            self.dirty = False
            await asyncio.to_thread(memory.note_interaction, self.device_id, self.last_activity, self.epoch)
        groups = {}
        for key, row in list(self.pending.items()):
            if row["pid"]:
                groups.setdefault(row["pid"], []).append((key, row))
        for pid, records in groups.items():
            if not force and len(records) < 5 and not any(EXPLICIT.match(r["text"]) for _, r in records):
                continue
            items = []
            for key, row in records:
                if self.pending.get(key) is row:
                    self.pending.pop(key)
                    items.append(dict(text=row["text"], observed_at=row["observed_at"]))
            if items and not self.invalidated:
                await consolidate(self.device_id, pid, items, self.epoch, self.sensitive)

    async def _run(self):
        while not self.invalidated:
            try:
                with suppress(TimeoutError):
                    await asyncio.wait_for(self.ready.wait(), 35)
                self.ready.clear()
                await self._drain(force=self.closing or time.time() - self.last_activity >= 30)
            except MemoryEpochChanged:
                self.invalidated = True
            except Exception as exc:
                logger.warning("[memory] 后台处理失败 %s", type(exc).__name__)
            if self.closing and not self.ready.is_set():
                break

    async def close(self):
        self.closing = True
        self.ready.set()
        if self.worker:
            await self.worker
        self.pending.clear()
        self.question = ""
        self.observations.clear()
