"""Device-scoped roles for external realtime models."""

from __future__ import annotations

import json
import uuid
from urllib.parse import parse_qs, urlsplit

from deskbot_server.client.flecket_live import realtime_url
from deskbot_server.dao.conversation_mapper import get_conversation, replace_roles
from deskbot_server.model.realtime import MOSS_MODEL, MOSS_MODEL_IDS, active_role, roles_for
from deskbot_server.service.conversation_service import conversation_profiles, reconnect_conversation


class RoleConflict(ValueError):
    pass


def _models(profiles: dict) -> dict[str, str]:
    flecket = profiles["flecket"]
    models = {MOSS_MODEL: "MOSS Live"}
    for preset in flecket["agents"]:
        models[preset["model"]] = preset["name"]
    model = parse_qs(urlsplit(realtime_url(flecket["url"])).query)["model"][0]
    models.setdefault(model, model)
    return models


def role_list(device_id: str | None) -> dict:
    row = get_conversation(device_id) if device_id else None
    return {"device_id": device_id, "roles": roles_for(row), "models": _models(conversation_profiles(row))}


def _fields(body: dict, models: dict, current: dict | None) -> dict:
    fields = {}
    for key, label, limit in (
        ("name", "角色名称", 80),
        ("description", "描述", 500),
        ("prompt", "System prompt", 4000),
        ("model", "外部模型", 128),
    ):
        value = body.get(key, "")
        if not isinstance(value, str) or len(value) > limit:
            raise ValueError(f"{label}最多 {limit} 字")
        fields[key] = value.strip() if key != "prompt" else value
    if not fields["name"] or not fields["prompt"].strip():
        raise ValueError("请填写角色名称和 System prompt")
    if fields["model"] in MOSS_MODEL_IDS:
        fields["model"] = MOSS_MODEL
    if fields["model"] not in models and not (current and current["model"] == fields["model"]):
        raise ValueError("请选择可用的外部模型")
    return fields


async def change_role(device_id: str | None, role_id: str | None, action: str, body: dict) -> dict:
    row = get_conversation(device_id) if device_id else None
    if not row:
        raise ValueError("请先在顶栏选择设备")
    if not isinstance(body, dict):
        raise ValueError("请求需要 JSON 对象")
    roles = roles_for(row)
    role = next((item for item in roles if item["id"] == role_id), None)
    if role_id is not None and role is None:
        raise KeyError(role_id)
    before = active_role(row)
    profiles = conversation_profiles(row)
    if action == "delete":
        roles.remove(role)
    elif action == "state":
        enabled = body.get("enabled")
        if not isinstance(enabled, bool):
            raise ValueError("请指定启动或禁用")
        if enabled:
            for item in roles:
                item["enabled"] = False
        role["enabled"] = enabled
    else:
        fields = _fields(body, _models(profiles), role)
        if any(r["name"] == fields["name"] and r is not role for r in roles):
            raise RoleConflict("当前设备已有同名角色")
        if role is None:
            roles.append({"id": uuid.uuid4().hex, "enabled": False, **fields})
        else:
            role.update(fields)
    after = next((item for item in roles if item["enabled"]), None)
    changed_session = (before and (before["id"], before["prompt"], before["model"])) != (
        after and (after["id"], after["prompt"], after["model"])
    )
    if changed_session and after:
        provider = "moss-live" if after["model"] in MOSS_MODEL_IDS else "flecket"
        if not profiles[provider]["configured"]:
            raise ValueError("请先在连接设置中配置该模型的密钥")
    if not replace_roles(device_id, row["agent_roles"], json.dumps(roles, ensure_ascii=False)):
        raise RoleConflict("角色列表已更新，请刷新后重试")
    if changed_session:
        await reconnect_conversation(device_id)
    return {"roles": roles}
