"""Conversation selection, device-scoped secrets and live connection switching."""

from __future__ import annotations

import json
from urllib.parse import urlencode, urlsplit

from deskbot_server.client.flecket_live import is_cloud_endpoint, realtime_url
from deskbot_server.config import get_config, read_secret
from deskbot_server.dao.conversation_mapper import get_conversation, update_conversation
from deskbot_server.model.realtime import (
    DEFAULT_PROMPT,
    DEFAULT_VOICE,
    FLECKET_CLOUD_URL,
    FLECKET_URL,
    MOSS_MODEL_IDS,
    MOSS_VOICES,
    FlecketConfig,
    MossLiveConfig,
    active_role,
)


def conversation_provider(device_id: str | None) -> str:
    row = get_conversation(device_id) if device_id else None
    return _provider(row, active_role(row))


def _provider(row, role) -> str:
    if role:
        return "moss-live" if role["model"] in MOSS_MODEL_IDS else "flecket"
    return _base_provider(row)


def _base_provider(row) -> str:
    return row["conversation_provider"] if row and row["conversation_provider"] in {"moss-live", "flecket"} else "flecket"


def _params(row) -> dict:
    try:
        value = json.loads(row.get("conversation_param") or "{}") if row else {}
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError):
        return {}


def _flecket_defaults() -> dict:
    return get_config().get("conversation", {}).get("flecket", {})


def _model_url(url: str, model: str) -> str:
    return urlsplit(realtime_url(url))._replace(query=urlencode({"model": model})).geturl()


def _cloud_device_key(raw: dict, url: str) -> str:
    return raw.get("cloud_api_key") or (raw.get("api_key") if is_cloud_endpoint(url) else "") or ""


def moss_config(device_id: str) -> MossLiveConfig:
    row = get_conversation(device_id)
    role = active_role(row)
    raw = _params(row)
    return MossLiveConfig(
        uses_device_key=bool(raw.get("api_key")),
        api_key=str(raw.get("api_key") or read_secret("MOSS_API_KEY")),
        voice=raw.get("voice") or DEFAULT_VOICE,
        prompt=role["prompt"] if role and role["model"] in MOSS_MODEL_IDS else raw.get("prompt") or DEFAULT_PROMPT,
        camera=raw.get("camera") is True,
    )


def flecket_config(device_id: str) -> FlecketConfig:
    row = get_conversation(device_id)
    raw = _params(row).get("flecket") or {}
    role = active_role(row)
    url = raw.get("url") or _flecket_defaults().get("url") or FLECKET_URL
    device_key = _cloud_device_key(raw, url) if is_cloud_endpoint(url) else raw.get("api_key")
    voice = raw.get("voice") or ""
    prompt = raw.get("prompt") or ""
    if role and role["model"] not in MOSS_MODEL_IDS:
        role_url = _model_url(url, role["model"])
        if role_url != realtime_url(url):
            voice = ""
        url, prompt = role_url, role["prompt"]
    return FlecketConfig(
        device_id=device_id,
        uses_device_key=bool(device_key),
        api_key=str(device_key or read_secret("FLECKET_API_KEY")),
        url=url,
        allow_barge_in=raw.get("allow_barge_in") is True,
        voice=voice,
        prompt=prompt,
        camera=raw.get("camera") is True,
    )


def conversation_profiles(row: dict | None) -> dict:
    raw = _params(row)
    flecket = raw.get("flecket") or {}
    defaults = _flecket_defaults()
    url = flecket.get("url") or defaults.get("url") or FLECKET_URL
    cloud_key = _cloud_device_key(flecket, url)
    env_key = read_secret("FLECKET_API_KEY")
    return {
        "moss-live": {
            "configured": bool(raw.get("api_key") or read_secret("MOSS_API_KEY")),
            "voice": raw.get("voice") or DEFAULT_VOICE,
            "voices": MOSS_VOICES,
            "prompt": raw.get("prompt") or DEFAULT_PROMPT,
            "camera": raw.get("camera") is True,
        },
        "flecket": {
            "configured": bool((cloud_key if is_cloud_endpoint(url) else flecket.get("api_key")) or env_key),
            "cloud_configured": bool(cloud_key or (env_key and is_cloud_endpoint(defaults.get("url") or FLECKET_URL))),
            "cloud_device_key": bool(cloud_key),
            "url": url,
            "agents": defaults.get("agents", []),
            "allow_barge_in": flecket.get("allow_barge_in") is True,
            "voice": flecket.get("voice") or "",
            "prompt": flecket.get("prompt") or "",
            "camera": flecket.get("camera") is True,
        },
    }


def conversation_status(device_id: str | None) -> dict:
    row = get_conversation(device_id) if device_id else None
    profiles = conversation_profiles(row)
    role = active_role(row)
    provider = _provider(row, role)
    current = dict(profiles[provider])
    if role:
        current["prompt"] = role["prompt"]
        if provider == "flecket":
            current["url"] = _model_url(current["url"], role["model"])
    return {"provider": provider, **current, "profiles": profiles, "active_role": role,
            "default_provider": _base_provider(row)}


async def save_conversation(device_id: str, body: dict, *, key_only: bool = False) -> dict:
    if not isinstance(body, dict):
        raise ValueError("请求需要 JSON 对象")
    if not device_id or not (row := get_conversation(device_id)):
        raise ValueError("请先选择已绑定的设备")
    provider = body.get("provider")
    if not isinstance(provider, str) or provider not in {"moss-live", "flecket"}:
        raise ValueError("请选择外部 Agent（flecket）或 MOSS Live；本地模型组合已移除")
    raw = _params(row)
    target = dict(raw.get("flecket") or {}) if provider == "flecket" else raw
    previous_url = target.get("url") or _flecket_defaults().get("url") or FLECKET_URL
    if key_only:
        value = body.get("api_key")
        if not isinstance(value, str) or not value.strip() or "*" in value or "•" in value:
            raise ValueError("请输入新的 API Key")
        body = {"api_key": value}
    if "model" in body:
        model = body["model"]
        if not isinstance(model, str) or not model or len(model) > 128 or any(c.isspace() or ord(c)<32 for c in model):
            raise ValueError("Agent 模型 ID 无效")
        if provider == "moss-live" and model not in MOSS_MODEL_IDS:
            raise ValueError("请选择 MOSS-Live-1.1")
        if provider == "flecket":
            if not conversation_profiles(row)["flecket"]["cloud_configured"]:
                raise ValueError("请先应用 Flecket Realtime API Key")
            if not is_cloud_endpoint(previous_url):
                target.pop("api_key", None)
            target["url"] = _model_url(FLECKET_CLOUD_URL, model)
    for key in ("url", "voice", "prompt", "camera", "api_key", "allow_barge_in"):
        if key not in body:
            continue
        value = body[key]
        if key in {"camera", "allow_barge_in"}:
            if not isinstance(value, bool):
                raise ValueError(f"{key} 必须为布尔值")
        elif not isinstance(value, str):
            raise ValueError(f"{key} 必须为字符串")
        if key == "voice" and provider != "flecket" and value not in MOSS_VOICES:
            raise ValueError("未知 MOSS 音色")
        if key == "voice" and provider == "flecket" and len(value) > 128:
            raise ValueError("flecket 音色名称最多 128 字符")
        if key == "url":
            if provider != "flecket":
                continue
            if not 1 <= len(value.strip()) <= 2048:
                raise ValueError("flecket 地址无效")
            value = realtime_url(value)
        if key == "prompt" and not (0 if provider == "flecket" else 1) <= len(value.strip()) <= 4000:
            raise ValueError("人设最多 4000 字，可留空使用 Agent 配置" if provider == "flecket" else "人设需要 1～4000 字")
        if key == "api_key":
            if not value.strip() or "*" in value or "•" in value:
                continue  # Blank/masked form preserves the existing credential.
            if len(value) > 512 or not value.isascii() or not value.isprintable() or any(c.isspace() for c in value):
                raise ValueError("密钥格式无效")
        if key == "api_key" and provider == "flecket":
            if key_only or is_cloud_endpoint(target.get("url") or previous_url):
                target["cloud_api_key"] = value
                if is_cloud_endpoint(previous_url):
                    target.pop("api_key", None)
                continue
        target[key] = value
    if provider == "moss-live" and not (raw.get("api_key") or read_secret("MOSS_API_KEY")):
        raise ValueError("请填写 MOSS Live 密钥，或设置服务端 MOSS_API_KEY")
    if provider == "flecket":
        url = target.get("url") or previous_url
        device_key = _cloud_device_key(target, url) if key_only or is_cloud_endpoint(url) else target.get("api_key")
        if not (device_key or read_secret("FLECKET_API_KEY")):
            raise ValueError("请填写 flecket API Key，或设置服务端 FLECKET_API_KEY")
        raw["flecket"] = target
    saved_provider = row["conversation_provider"] if key_only else provider
    if not update_conversation(device_id, saved_provider, json.dumps(raw, ensure_ascii=False),
                               row["conversation_param"], row["conversation_provider"]):
        raise ValueError("设备设置已更新，请刷新后重试")
    key_used_now = provider == _provider(row, active_role(row)) and (provider != "flecket" or is_cloud_endpoint(previous_url))
    if not key_only or key_used_now:
        await reconnect_conversation(device_id)
    return conversation_status(device_id)


async def reconnect_conversation(device_id: str) -> None:
    # A reconnect gives each upstream session one ROM connection generation.
    from deskbot_server.service.device_ws_service import DeviceWsService

    hub = DeviceWsService.instance()
    if hub:
        await hub.interrupt_current_playback(device_id, reason="conversation_switch")
        ws = hub._get_ws(device_id)
        if ws:
            await hub._close_old_connection(device_id, ws)


async def flecket_usage(device_id: str):
    from deskbot_server.client.flecket_catalog import load_usage

    if not device_id or not (row := get_conversation(device_id)):
        raise ValueError("请先选择已绑定的设备")
    raw = _params(row).get("flecket") or {}
    key = _cloud_device_key(raw, raw.get("url") or _flecket_defaults().get("url") or FLECKET_URL)
    if not key:
        raise ValueError("请先为当前设备应用 Flecket API Key")
    return await load_usage(key, device_id)
