"""解析设备显式配置的独立语音适配器。"""

from __future__ import annotations


from deskbot_server.client.asr.doubao import DOUBAO_ASR_FIELDS, _is_masked_secret
from deskbot_server.client.asr.doubao_adapter import DoubaoAsrAdapter
from deskbot_server.client.registry import shared_client
from deskbot_server.config import get_config as load_config
from deskbot_server.dao.device_mapper import get_asr_param, get_asr_provider
from deskbot_server.model.errors import ServiceNotBoundError
from deskbot_server.model.settings import AppSettings
from deskbot_server.ports.asr import AsrPort


DEFAULT_ASR_PROVIDER = ""
SUPPORTED_ASR_PROVIDERS = ("doubao",)


def resolve_asr_provider(device_id: str | None) -> str:
    if not device_id:
        return DEFAULT_ASR_PROVIDER
    provider = get_asr_provider(device_id)
    return provider if provider in SUPPORTED_ASR_PROVIDERS else DEFAULT_ASR_PROVIDER


def _doubao_overrides(params: dict) -> dict[str, str]:
    """从 asr_param["doubao"] 提取干净覆盖字段（白名单 + 非空 + 非掩码）。"""
    raw = params.get("doubao") or {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for key in DOUBAO_ASR_FIELDS:
        val = str(raw.get(key) or "").strip()
        if val and not _is_masked_secret(val):
            out[key] = val
    return out


def resolve_asr_adapter(device_id: str | None = None, settings: AppSettings | None = None) -> AsrPort:
    """按设备解析 ASR adapter（无状态，可每次调用构造）。

    参数优先级：设备 asr_param > 内置默认（密钥仅设备级）。
    """
    provider = resolve_asr_provider(device_id)
    if settings is None:
        settings = AppSettings.from_config(load_config())
    params = get_asr_param(device_id) if device_id else {}
    if provider == "doubao":
        return shared_client(DoubaoAsrAdapter, settings, overrides=_doubao_overrides(params))
    raise ServiceNotBoundError("设备未配置独立 ASR 服务")
