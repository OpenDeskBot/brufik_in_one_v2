"""按配置构造 ASR 适配器。"""

from __future__ import annotations

import logging

from deskbot_server.client.asr.doubao_adapter import DoubaoAsrAdapter
from deskbot_server.client.asr.funasr_adapter import FunAsrAdapter
from deskbot_server.model.settings import AppSettings

logger = logging.getLogger("deskbot-server")


def build_asr_adapter(provider: str, settings: AppSettings, *, overrides=None):
    """按 provider 装配 ASR adapter（设备级路由见 client/asr/resolve.py）：
    funasr=独立 funasr 进程（默认）；doubao=火山云端 ASR。
    进程内 FunASR 已于 v1.2.0 移除（funasr 完全独立化，见 externals/funasr）。
    """
    if provider == "doubao":
        return DoubaoAsrAdapter(settings, overrides=overrides)
    if provider != "funasr":
        logger.warning("[ASR] 未知 provider=%r，回落 funasr", provider)
    return FunAsrAdapter(settings.asr.external_url, settings.asr.text_filter)
