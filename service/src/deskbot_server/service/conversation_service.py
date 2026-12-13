"""Conversation selection, device-scoped secrets and live connection switching."""

from __future__ import annotations

import asyncio
import json
from dataclasses import asdict
from urllib.parse import urlencode, urlsplit

from deskbot_server.client.flecket_live import is_cloud_endpoint, realtime_url
from deskbot_server.config import get_config, read_secret
from deskbot_server.dao import device_mapper
from deskbot_server.dao.conversation_mapper import get_conversation, update_conversation
from deskbot_server.db.models import DevicePolicy
from deskbot_server.db.transaction import transaction
from deskbot_server.model.dynamic_prompt import DynamicPrompt
from deskbot_server.model.errors import DataAccessError
from deskbot_server.model.realtime import (
    AGENT_TOOL_GROUPS,
    DEFAULT_FACE_GREETING_PROMPT,
    DEFAULT_PERSONA,
    DEFAULT_VOICE,
    FLECKET_CLOUD_URL,
    FLECKET_URL,
    LEGACY_FACE_GREETING_PROMPT,
    MOSS_MODEL_IDS,
    MOSS_VOICES,
    AgentPreferences,
    FlecketConfig,
    MossLiveConfig,
)
from deskbot_server.service.device_identity_service import ensure_device_identity
from deskbot_server.utils.async_helpers import run_blocking


def conversation_provider(device_id: str | None) -> str:
    row = get_conversation(device_id) if device_id else None
    return _provider(row)


def connected_provider(device_id: str) -> str:
    """Called only on the authenticated main link, never during provisioning or settings reads."""
    row = get_conversation(device_id)
    if row and not row["activated_at"]:
        device_mapper.mark_activated(device_id)
    return _provider(row)


def _provider(row) -> str:
    return row["conversation_provider"] if row and row["conversation_provider"] in {"moss-live", "flecket"} else "flecket"


def _params(row) -> dict:
    try:
        value = json.loads(row.get("conversation_param") or "{}") if row else {}
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError):
        return {}


LEGACY_PERSONA = '你是"小歪"，桌面上活泼俏皮、温柔体贴的小型陪伴机器人。情绪用眼睛、表情、动作明显表达，不只靠说话。识别到用户名就称呼那个名字；说话口语化、简短自然，像好朋友，不书面腔、不客套、不自我介绍。'


def _agent_preferences(params: dict) -> AgentPreferences:
    from deskbot_server.service.device_data_paths import load_llm_system_prompt

    saved = params.get("agent")
    saved = saved if isinstance(saved, dict) else {}
    persona = saved.get("persona")
    if not isinstance(persona, str) or not persona.strip() or persona.strip() == LEGACY_PERSONA:
        persona = load_llm_system_prompt().partition("\n\n")[0].strip()
        if not persona or persona == LEGACY_PERSONA:
            persona = DEFAULT_PERSONA
    greeting = saved.get("face_greeting_prompt")
    if not isinstance(greeting, str) or not greeting.strip() or greeting.strip() == LEGACY_FACE_GREETING_PROMPT:
        greeting = DEFAULT_FACE_GREETING_PROMPT
    return AgentPreferences(
        persona=persona,
        face_greeting_prompt=greeting,
        **{key: saved[key] for key in (*AGENT_TOOL_GROUPS, "face_greeting", "memory_auto", "memory_sensitive", "memory_care") if key in saved},
    )


async def save_agent_preferences(device_id: str, changes: dict) -> dict:
    if not device_id or not (row := get_conversation(device_id)):
        raise ValueError("请先选择已绑定的设备")
    if isinstance(changes, dict):
        # Cached settings pages may still send the retired clock flag with the persona.
        changes = {key: value for key, value in changes.items() if key != "include_time"}
    if not isinstance(changes, dict) or not changes or changes.keys() - {"persona", "face_greeting", "face_greeting_prompt", "memory_auto", "memory_sensitive", "memory_care", *AGENT_TOOL_GROUPS}:
        raise ValueError("无效的 Agent 设置")
    params = _params(row)
    saved = dict(params.get("agent") or {})
    saved.pop("include_time", None)
    for name, value in changes.items():
        if name == "face_greeting_prompt" and isinstance(value, str) and value.strip() in {"", DEFAULT_FACE_GREETING_PROMPT}:
            saved.pop(name, None)
            continue
        if name in {"persona", "face_greeting_prompt"}:
            label, limit = ("人设", 4000) if name == "persona" else ("问候提示词", 1000)
            if not isinstance(value, str) or not value.strip() or len(value) > limit:
                raise ValueError(f"{label}需要 1～{limit} 个字符")
            value = value.strip()
        elif not isinstance(value, bool):
            raise ValueError("开关必须为布尔值")
        saved[name] = value
    params["agent"] = saved
    if not update_conversation(device_id, row["conversation_provider"], json.dumps(params, ensure_ascii=False),
                               row["conversation_param"], row["conversation_provider"]):
        raise ValueError("设备设置已更新，请刷新后重试")
    if any(changes.get(key) is False for key in ("memory", "memory_auto", "memory_sensitive")):
        from deskbot_server.service.memory_service import invalidate_pending
        await asyncio.to_thread(invalidate_pending, device_id)
    await reconnect_conversation(device_id)
    return asdict(_agent_preferences(params))


def _flecket_defaults() -> dict:
    return get_config().get("conversation", {}).get("flecket", {})


def _model_url(url: str, model: str) -> str:
    return urlsplit(realtime_url(url))._replace(query=urlencode({"model": model})).geturl()


def _validate_model(model: str) -> None:
    if not isinstance(model, str) or not 1 <= len(model) <= 128 or not model.isprintable() or any(c.isspace() for c in model):
        raise ValueError("Agent 模型 ID 无效")


def _validate_key(value: str) -> None:
    if (not 1 <= len(value) <= 512 or not value.isascii() or not value.isprintable()
            or "*" in value or any(c.isspace() for c in value)):
        raise ValueError("密钥格式无效")


def _cloud_device_key(raw: dict, url: str) -> str:
    return raw.get("cloud_api_key") or (raw.get("api_key") if is_cloud_endpoint(url) else "") or ""


def moss_config(device_id: str) -> MossLiveConfig:
    row = get_conversation(device_id)
    raw = _params(row)
    return MossLiveConfig(
        agent=_agent_preferences(raw),
        api_key=str(raw.get("api_key") or read_secret("MOSS_API_KEY")),
        voice=raw.get("voice") or DEFAULT_VOICE,
        camera=raw.get("camera", True) is True,
        dynamic_prompt=DynamicPrompt.for_device(device_id, row and row.get("activated_at")),
    )


def flecket_config(device_id: str) -> FlecketConfig:
    row = get_conversation(device_id)
    params = _params(row)
    raw = params.get("flecket") or {}
    url = raw.get("url") or _flecket_defaults().get("url") or FLECKET_URL
    device_key = _cloud_device_key(raw, url) if is_cloud_endpoint(url) else raw.get("api_key")
    return FlecketConfig(
        device_id=device_id,
        agent=_agent_preferences(params),
        api_key=str(device_key or read_secret("FLECKET_API_KEY")),
        url=url,
        allow_barge_in=raw.get("allow_barge_in", True) is True,
        voice=raw.get("voice") or "",
        camera=raw.get("camera", True) is True,
        dynamic_prompt=DynamicPrompt.for_device(device_id, row and row.get("activated_at")),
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
            "camera": raw.get("camera", True) is True,
        },
        "flecket": {
            "configured": bool((cloud_key if is_cloud_endpoint(url) else flecket.get("api_key")) or env_key),
            "cloud_configured": bool(cloud_key or (env_key and is_cloud_endpoint(defaults.get("url") or FLECKET_URL))),
            "url": url,
            "agents": defaults.get("agents", []),
            "allow_barge_in": flecket.get("allow_barge_in", True) is True,
            "voice": flecket.get("voice") or "",
            "camera": flecket.get("camera", True) is True,
        },
    }


def conversation_status(device_id: str | None) -> dict:
    row = get_conversation(device_id) if device_id else None
    profiles = conversation_profiles(row)
    provider = _provider(row)
    return {"provider": provider, "agent": asdict(_agent_preferences(_params(row))), **profiles[provider], "profiles": profiles, "default_provider": provider}


async def provision_flecket(device_id: str, model: str, api_key: str, voice: str) -> None:
    _validate_model(model)
    _validate_key(api_key)
    if voice and (len(voice) > 128 or not voice.isprintable() or voice != voice.strip()):
        raise ValueError("Flecket 音色无效")
    if device_id != device_id.strip():
        raise ValueError("设备 ID 不能包含首尾空白")
    if await run_blocking(_store_flecket_provisioning, device_id, model, api_key, voice):
        await reconnect_conversation(device_id)


def _store_flecket_provisioning(device_id: str, model: str, api_key: str, voice: str) -> bool:
    """Commit identity and settings together. Return whether the active provider changed settings."""
    with transaction() as tx:
        ensure_device_identity(device_id, transaction=tx)
        row = get_conversation(device_id, transaction=tx)
        params = _params(row)
        current = params.get("flecket") or {}
        grant = {"url": _model_url(FLECKET_CLOUD_URL, model), "cloud_api_key": api_key, "voice": voice}
        policy = tx.get(DevicePolicy, device_id)
        if policy is None:
            policy = DevicePolicy(device_id=device_id)
            tx.add(policy)
        policy.factory_flecket = json.dumps(grant, ensure_ascii=False)
        updated = {**current, **grant}
        updated.pop("api_key", None)  # Retire the credential tied to the previous endpoint.
        if current == updated:
            return False
        params["flecket"] = updated
        if not update_conversation(device_id, row["conversation_provider"], json.dumps(params, ensure_ascii=False),
                                   row["conversation_param"], row["conversation_provider"], transaction=tx):
            raise DataAccessError("conflict")
        return _provider(row) == "flecket"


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
        _validate_model(model)
        if provider == "moss-live" and model not in MOSS_MODEL_IDS:
            raise ValueError("请选择 MOSS-Live-1.1")
        if provider == "flecket":
            if not conversation_profiles(row)["flecket"]["cloud_configured"]:
                raise ValueError("请先应用 Flecket Realtime API Key")
            if not is_cloud_endpoint(previous_url):
                target.pop("api_key", None)
            target["url"] = _model_url(FLECKET_CLOUD_URL, model)
    for key in ("url", "voice", "camera", "api_key", "allow_barge_in"):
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
        if key == "api_key":
            if not value.strip() or "*" in value or "•" in value:
                continue  # Blank/masked form preserves the existing credential.
            _validate_key(value)
        if key == "api_key" and provider == "flecket" and (
            key_only or is_cloud_endpoint(target.get("url") or previous_url)
        ):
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
    key_used_now = provider == _provider(row) and (provider != "flecket" or is_cloud_endpoint(previous_url))
    if not key_only or key_used_now:
        await reconnect_conversation(device_id)
    return conversation_status(device_id)


async def reconnect_conversation(device_id: str) -> None:
    from deskbot_server.service.device_ws_service import DeviceWsService

    hub = DeviceWsService.instance()
    entry = hub._devices.get(device_id) if hub else None
    if entry and entry.link:
        entry.link.refresh()
