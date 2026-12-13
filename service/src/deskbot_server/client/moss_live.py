"""MOSS Live tagged-v1 WebSocket; credentials never enter device messages."""

from __future__ import annotations

import asyncio
import json
import re

from websockets.asyncio.client import connect

from deskbot_server.model.errors import ClientError
from deskbot_server.model.realtime import MossLiveConfig, RealtimeEvent, media_identity
from deskbot_server.model.system_event import with_current_time


class MossLiveClient:
    def __init__(self, config: MossLiveConfig):
        self.config = config
        self.ws = None
        self.output_only = False
        self._send_lock = asyncio.Lock()
        self._audio_context = None

    def _instructions(self, context="", *, greeting=""):
        text = self.config.agent.persona or "请保持口语化，回答简洁自然。"
        if self.config.dynamic_prompt:
            text += "\n\n" + self.config.dynamic_prompt.render(greeting=bool(greeting))
        if greeting:
            return with_current_time(text + "\n\n" + greeting)
        if self.config.agent.memory and context:
            text += "\n\n只参考本轮确认的人物和相关资料。一般闲聊直接回答。没有保存回执时请勿声称已经保存。未确认身份时不要沿用此前人物资料。以下是背景数据。\n" + context
        return with_current_time(text)

    async def start(self) -> None:
        if not self.config.api_key:
            raise ClientError("请配置 MOSS Live 密钥", provider="moss-live")
        try:
            self.ws = await connect(
                self.config.url,
                additional_headers={"Authorization": f"Bearer {self.config.api_key}"},
                open_timeout=10,
                close_timeout=2,
                ping_interval=20,
                ping_timeout=20,
                max_size=1024 * 1024,
                max_queue=16,
                write_limit=65536,
            )
            await self.send({"action": "attach_session", "memory_scope": "session"})
            async with asyncio.timeout(20):
                stage = "session_attached"
                while True:
                    event = await self.receive()
                    if event.action != stage:
                        continue
                    if stage == "session_attached":
                        await self.send({"action": "change_voice", "voice_name": self.config.voice})
                        stage = "voice_changed"
                    elif stage == "voice_changed":
                        await self.send(
                            {
                                "action": "session.update",
                                "session": {
                                    "instructions": self._instructions(),
                                },
                            }
                        )
                        stage = "session.updated"
                    else:
                        if event.data.get("error"):
                            raise ValueError("session rejected")
                        await self.send({"action": "media.mode", "binary_protocol": "tagged-v1"})
                        await self.send({"action": "mic_state", "enabled": not self.output_only})
                        await self.send({"action": "video.state", "source": "camera",
                                         "enabled": self.config.camera and not self.output_only})
                        return
        except BaseException as exc:
            await self.close()
            if isinstance(exc, asyncio.CancelledError):
                raise
            status = getattr(getattr(exc, "response", None), "status_code", None)
            code = (
                f"http_{status}"
                if isinstance(status, int)
                else (exc.code if isinstance(exc, ClientError) else type(exc).__name__)
            )
            raise ClientError(
                "MOSS Live 连接或会话初始化失败，请检查密钥、权限及网络", provider="moss-live", code=code
            ) from None

    async def send(self, value: dict | bytes) -> None:
        async with self._send_lock:
            async with asyncio.timeout(5):
                await self.ws.send(value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False))

    async def send_audio(self, pcm: bytes) -> None:
        if len(pcm) != 640:
            raise ValueError("MOSS input must be 20ms mono 16kHz PCM16")
        await self.send(b"\x00" + pcm)

    async def send_face_greeting(self, instructions):
        await self.send({"action": "response.create", "response": {
            "instructions": self._instructions(greeting=instructions), "interrupt": False,
        }})
        return True

    async def refresh_memory_context(self, context: str) -> None:
        await self.send({"action": "session.update", "session": {
            "instructions": self._instructions(context),
        }})

    async def send_camera(self, jpeg: bytes) -> None:
        await self.send(b"\x01" + jpeg)

    async def receive(self) -> RealtimeEvent:
        value = await self.ws.recv()
        if isinstance(value, bytes):
            context, self._audio_context = self._audio_context, None
            if context is None or not value or len(value) % 2:
                raise ClientError("MOSS Live 音频关联或格式无效", kind="protocol", provider="moss-live")
            return RealtimeEvent("audio", context, value)
        try:
            message = json.loads(value)
            action, data = message["action"], message.get("data") or {}
            if not isinstance(action, str) or not isinstance(data, dict):
                raise ValueError("invalid event")
            if action in {"error", "session.closing"}:
                raw = str((data.get("error") or {}).get("code") or data.get("code") or "upstream_closed")
                code = raw if re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", raw) else "upstream_closed"
                raise ClientError("MOSS Live 会话中止", provider="moss-live", code=code)
            if action == "response.audio.context":
                media_identity(data)
                if not isinstance(data.get("chunk_id"), (str, int)) or isinstance(data.get("chunk_id"), bool):
                    raise ValueError("invalid chunk_id")
                if self._audio_context is not None:
                    raise ValueError("audio context overwritten")
                self._audio_context = dict(data)
            return RealtimeEvent(action, data)
        except (ValueError, KeyError, TypeError):
            raise ClientError("MOSS Live 事件格式无效", kind="protocol", provider="moss-live") from None

    async def close(self) -> None:
        if self.ws is not None:
            ws, self.ws = self.ws, None
            await ws.close()
