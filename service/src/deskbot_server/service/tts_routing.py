"""解析设备显式配置的独立语音适配器。"""

from __future__ import annotations


from deskbot_server.client.registry import shared_client
from deskbot_server.client.tts.doubao import DOUBAO_TTS_FIELDS, _is_masked_secret
from deskbot_server.client.tts.doubao_phoneme import DoubaoPhonemeTtsAdapter
from deskbot_server.client.tts.factory import DEFAULT_TTS_PROVIDER, SUPPORTED_TTS_PROVIDERS
from deskbot_server.client.tts.macos_adapter import MacOsTtsAdapter
from deskbot_server.config import get_config as load_config
from deskbot_server.dao.device_mapper import get_tts_param, get_tts_provider
from deskbot_server.model.errors import ServiceNotBoundError
from deskbot_server.model.settings import AppSettings
from deskbot_server.ports.tts import TtsPort


def resolve_tts_provider(device_id: str | None) -> str:
    if not device_id:
        return DEFAULT_TTS_PROVIDER
    provider = get_tts_provider(device_id)
    return provider if provider in SUPPORTED_TTS_PROVIDERS else DEFAULT_TTS_PROVIDER


def _clean_overrides(raw: object, fields: tuple[str, ...]) -> dict[str, str]:
    """白名单 + 非空 + 非掩码提取覆盖字段。"""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for key in fields:
        val = str(raw.get(key) or "").strip()
        if val and not _is_masked_secret(val):
            out[key] = val
    return out


def _doubao_overrides(params: dict) -> dict[str, str]:
    return _clean_overrides(params.get("doubao"), DOUBAO_TTS_FIELDS)


def resolve_tts_adapter(device_id: str | None = None, settings: AppSettings | None = None) -> TtsPort:
    """按设备解析 TTS adapter（轻量构造，可每次调用）。

    参数优先级：设备 tts_param > 内置默认（密钥仅设备级）。
    """
    provider = resolve_tts_provider(device_id)
    if settings is None:
        settings = AppSettings.from_config(load_config())
    params = get_tts_param(device_id) if device_id else {}
    if provider == "macos":
        return shared_client(
            MacOsTtsAdapter, settings, overrides=_clean_overrides(params.get("macos"), ("voice", "rate"))
        )
    if provider == "doubao":
        return shared_client(DoubaoPhonemeTtsAdapter, settings, overrides=_doubao_overrides(params))
    raise ServiceNotBoundError("设备未配置独立 TTS 服务")
