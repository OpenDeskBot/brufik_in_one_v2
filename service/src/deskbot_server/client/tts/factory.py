from __future__ import annotations

import logging

from deskbot_server.client.tts.doubao_phoneme import DoubaoPhonemeTtsAdapter
from deskbot_server.client.tts.macos_adapter import MacOsTtsAdapter
from deskbot_server.model.errors import ServiceNotBoundError
from deskbot_server.model.settings import AppSettings
from deskbot_server.ports.tts import TtsPort

logger = logging.getLogger("deskbot-server")

DEFAULT_TTS_PROVIDER = ""
SUPPORTED_TTS_PROVIDERS = ("doubao", "macos")


def build_tts_adapter(settings: AppSettings) -> TtsPort:
    """构造已配置的独立 TTS 适配器。"""
    provider = (settings.tts.provider or DEFAULT_TTS_PROVIDER).strip().lower()
    if provider == "macos":
        return MacOsTtsAdapter(settings)
    if provider == "doubao":
        logger.info("[TTS] provider=doubao（时间戳/拼音均分音素口型）")
        return DoubaoPhonemeTtsAdapter(settings)
    raise ServiceNotBoundError("未配置独立 TTS 服务")
