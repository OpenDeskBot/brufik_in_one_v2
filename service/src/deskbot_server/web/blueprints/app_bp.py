from __future__ import annotations

from fastapi import APIRouter, Request

from deskbot_server.controller.decorators import access
from deskbot_server.model.memory import SECTIONS, MemoryVersionConflict
from deskbot_server.service.device_data_service import clear_device_data
from deskbot_server.service.face_profile_service import (
    delete_face_profile,
    list_face_profiles_summary,
    update_face_profile_name,
)
from deskbot_server.service.memory_service import (
    bind_identity,
    ensure_person,
    get_memory,
    link_profile_memories,
    list_memory_for_device,
    list_people,
    manage_entries,
    read_person,
    update_person,
)
from deskbot_server.service.miot_service import (
    authorize_and_sync,
    error_payload,
    get_bind_url,
    get_status,
    load_homes_cache,
    miot_sdk_available,
    parse_auth_payload,
    sync_homes,
)
from deskbot_server.service.miot_service import unbind as miot_unbind
from deskbot_server.service.scheduled_task_service import (
    count_scheduled_tasks_for_device,
    create_scheduled_task,
    delete_scheduled_task,
    get_scheduled_task,
    list_scheduled_tasks_for_device,
    update_scheduled_task,
)
from deskbot_server.service.user_service import UserService
from deskbot_server.service.voice_profile_service import (
    delete_voice_profile,
    list_voice_profiles_summary,
    update_voice_profile_name,
)
from deskbot_server.web.deps import RequireUser
from deskbot_server.web.helpers import fetch_live_device_details
from deskbot_server.web.session_device import clear_current_device, get_current_device_id, set_current_device_id
from deskbot_server.web.urls import flash, url_for
from deskbot_server.web.view_helpers import ViewAPIRoute, form_get, get_json, jsonify, redirect

router = APIRouter(route_class=ViewAPIRoute, prefix="/app", tags=["app"])


@router.post("/settings/profile")
@access('user')
def update_profile_post(request: Request, user: RequireUser):
    try:
        UserService().update_display_name(user.id, form_get(request, "display_name") or "")
    except ValueError as exc:
        flash(request, str(exc), "error")
        return redirect(url_for("app2c.advanced"))
    flash(request, "用户名称已更新", "success")
    return redirect(url_for("app2c.advanced"))


@router.post("/settings/password")
@access('user')
def change_password_post(request: Request, user: RequireUser):
    old_password = form_get(request, "old_password") or ""
    new_password = form_get(request, "new_password") or ""
    confirm = form_get(request, "confirm_password") or ""
    if new_password != confirm:
        flash(request, "两次新密码不一致", "error")
        return redirect(url_for("app2c.advanced"))
    try:
        UserService().change_password(user.id, old_password, new_password)
    except ValueError as exc:
        flash(request, str(exc), "error")
        return redirect(url_for("app2c.advanced"))
    flash(request, "密码已更新", "success")
    return redirect(url_for("app2c.advanced"))


@router.get("/api/devices")
@access('user')
def api_list_devices(request: Request, user: RequireUser):
    devices = UserService().list_devices(user.id)
    live_map = fetch_live_device_details(user_id=user.id)
    current = get_current_device_id(request)
    return jsonify(
        {
            "ok": True,
            "devices": [
                {
                    "id": d.id,
                    "device_id": d.device_id,
                    "display_name": d.display_name or d.device_id,
                    "claimed_at": d.claimed_at.isoformat() if d.claimed_at else None,
                    "online": live_map.get(d.device_id, {}).get("online", False),
                    "last_seen": live_map.get(d.device_id, {}).get("last_seen", "—"),
                    "last_sync": live_map.get(d.device_id, {}).get("last_sync", "—"),
                    "is_current": d.device_id == current,
                }
                for d in devices
            ],
            "current_device_id": current,
        }
    )


@router.post("/api/devices/claim-code")
@access('user')
async def api_request_claim_code(request: Request, user: RequireUser):
    from deskbot_server.service.device_pairing import request_pairing
    from deskbot_server.service.device_ws_service import DeviceWsService

    payload = get_json(request, silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "请求格式有误"}), 400
    did = str(payload.get("device_id") or "").strip()
    try:
        seconds = await request_pairing(DeviceWsService.instance(), user.id, did)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True, "expires_in": seconds})


@router.post("/api/devices")
@access('user')
async def api_bind_device(request: Request, user: RequireUser):
    payload = get_json(request, silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "请求格式有误"}), 400
    device_id = str(payload.get("device_id") or form_get(request, "device_id") or "").strip()
    display_name = str(payload.get("display_name") or "").strip() or None
    if not device_id:
        return jsonify({"ok": False, "error": "绑定失败：请输入 device_id"}), 400
    try:
        from deskbot_server.auth.device_key import device_lock
        from deskbot_server.service.device_ws_service import DeviceWsService
        from deskbot_server.utils.async_helpers import run_blocking

        async with device_lock(device_id):
            from deskbot_server.service.device_pairing import MAX_ATTEMPTS
            hub = DeviceWsService.instance()
            entry = hub._devices.get(device_id) if hub else None
            link = entry.link if entry else None
            try:
                device = await run_blocking(UserService().bind_device, user.id, device_id,
                                            display_name=display_name, claim_code=str(payload.get("claim_code") or ""))
            except ValueError:
                if link and link.pairing and link.pairing.attempts >= MAX_ATTEMPTS:
                    link.finish_pairing()
                raise
            if link:
                link.finish_pairing()
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    set_current_device_id(request, device.device_id)
    return jsonify(
        {
            "ok": True,
            "message": "绑定成功",
            "device": {"device_id": device.device_id},
            "current_device_id": device.device_id,
        }
    )


@router.post("/api/devices/select")
@access('user')
def api_select_device(request: Request, user: RequireUser):
    payload = get_json(request, silent=True) or {}
    device_id = str(payload.get("device_id") or "").strip()
    if not device_id:
        clear_current_device(request)
        return jsonify({"ok": True, "current_device_id": None})
    if not UserService().user_owns_device(user.id, device_id):
        return jsonify({"ok": False, "error": "设备不属于当前账号"}), 403
    set_current_device_id(request, device_id)
    return jsonify({"ok": True, "current_device_id": device_id})


@router.delete("/api/devices/{device_id}")
@access('user')
async def api_unbind_device(request: Request, user: RequireUser, device_id: str):
    if request.query_params.get("transfer") != "1":
        return jsonify({"ok": False, "error": "请确认解绑并清除私人数据"}), 400
    try:
        released = await UserService().unbind_device(user.id, device_id)
    except ValueError:
        return jsonify({"ok": False, "error": "设备 ID 无效"}), 400
    except (OSError, TimeoutError):
        return jsonify({"ok": False, "error": "清理未完成，设备仍归当前账号，请重试"}), 503
    if not released:
        return jsonify({"ok": False, "error": "设备不存在"}), 404
    if request.session.get("current_device_id") == device_id:
        clear_current_device(request)
    return jsonify({"ok": True})


@router.delete("/api/devices/{device_id}/data")
@access('user')
def api_clear_device_data(request: Request, user: RequireUser, device_id: str):
    """清空设备全部云端数据（保留绑定与设备设置）。"""
    if not UserService().validate_device_id(device_id):
        return jsonify({"ok": False, "error": "device_id 格式无效（允许字母数字 _ . -）"}), 400
    # 与其它设备接口一致：不区分「不存在」与「非本人」，避免泄漏设备是否存在
    if not UserService().user_owns_device(user.id, device_id):
        return jsonify({"ok": False, "error": "设备不属于当前账号"}), 403
    result = clear_device_data(device_id)
    if result["errors"]:
        return jsonify(
            {
                "ok": False,
                "error": "部分数据清除失败：" + result["errors"][0],
                "device_id": device_id,
                "deleted": result["deleted"],
                "errors": result["errors"],
            }
        ), 500
    return jsonify(
        {
            "ok": True,
            "message": f"已清除 {device_id} 的全部云端数据",
            "device_id": device_id,
            "deleted": result["deleted"],
            "files": result["files"],
        }
    )


@router.get("/api/scheduled-tasks")
@access('user')
def api_list_scheduled_tasks(request: Request, user: RequireUser):
    device_id = str(request.query_params.get("device_id") or get_current_device_id(request) or "").strip()
    if not device_id:
        return jsonify({"ok": False, "error": "请先选择设备"}), 400
    if not UserService().user_owns_device(user.id, device_id):
        return jsonify({"ok": False, "error": "设备不属于当前账号"}), 403
    page = max(1, int(request.query_params.get("page") or 1))
    per_page = int(request.query_params.get("per_page") or 10)
    if per_page not in (10, 50, 100, 200):
        per_page = 10
    total = count_scheduled_tasks_for_device(device_id)
    total_pages = max(1, (total + per_page - 1) // per_page) if total else 1
    if page > total_pages:
        page = total_pages
    offset = (page - 1) * per_page
    tasks = list_scheduled_tasks_for_device(device_id, limit=per_page, offset=offset)
    return jsonify(
        {
            "ok": True,
            "device_id": device_id,
            "tasks": tasks,
            "page": page,
            "per_page": per_page,
            "total": total,
            "total_pages": total_pages,
        }
    )


@router.get("/api/face-profiles")
@access('user')
def api_list_face_profiles(request: Request, user: RequireUser):
    device_id = str(request.query_params.get("device_id") or get_current_device_id(request) or "").strip()
    if not device_id:
        return jsonify({"ok": False, "error": "请先选择设备"}), 400
    if not UserService().user_owns_device(user.id, device_id):
        return jsonify({"ok": False, "error": "设备不属于当前账号"}), 403
    profiles = link_profile_memories(device_id, "face", list_face_profiles_summary(device_id=device_id))
    return jsonify({"ok": True, "device_id": device_id, "profiles": profiles})


@router.delete("/api/face-profiles/{profile_id}")
@access('user')
def api_delete_face_profile(request: Request, user: RequireUser, profile_id: int):
    device_id = str(request.query_params.get("device_id") or get_current_device_id(request) or "").strip()
    if not device_id:
        return jsonify({"ok": False, "error": "请先选择设备"}), 400
    if not UserService().user_owns_device(user.id, device_id):
        return jsonify({"ok": False, "error": "设备不属于当前账号"}), 403
    if not delete_face_profile(profile_id, device_id=device_id):
        return jsonify({"ok": False, "error": "人脸档案不存在"}), 404
    return jsonify({"ok": True})


@router.put("/api/face-profiles/{profile_id}")
@router.patch("/api/face-profiles/{profile_id}")
@access('user')
def api_update_face_profile(request: Request, user: RequireUser, profile_id: int):
    device_id = str(request.query_params.get("device_id") or get_current_device_id(request) or "").strip()
    if not device_id:
        return jsonify({"ok": False, "error": "请先选择设备"}), 400
    if not UserService().user_owns_device(user.id, device_id):
        return jsonify({"ok": False, "error": "设备不属于当前账号"}), 403
    payload = get_json(request, silent=True) or {}
    name = str(payload.get("name") or "").strip()
    if not name:
        return jsonify({"ok": False, "error": "name 不能为空"}), 400
    try:
        profile = update_face_profile_name(profile_id, name, device_id=device_id)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    if profile is None:
        return jsonify({"ok": False, "error": "人脸档案不存在"}), 404
    return jsonify({"ok": True, "profile": profile})


@router.get("/api/voice-profiles")
@access('user')
def api_list_voice_profiles(request: Request, user: RequireUser):
    device_id = str(request.query_params.get("device_id") or get_current_device_id(request) or "").strip()
    if not device_id:
        return jsonify({"ok": False, "error": "请先选择设备"}), 400
    if not UserService().user_owns_device(user.id, device_id):
        return jsonify({"ok": False, "error": "设备不属于当前账号"}), 403
    profiles = link_profile_memories(device_id, "voice", list_voice_profiles_summary(device_id=device_id))
    return jsonify({"ok": True, "device_id": device_id, "profiles": profiles})


@router.delete("/api/voice-profiles/{profile_id}")
@access('user')
def api_delete_voice_profile(request: Request, user: RequireUser, profile_id: int):
    device_id = str(request.query_params.get("device_id") or get_current_device_id(request) or "").strip()
    if not device_id:
        return jsonify({"ok": False, "error": "请先选择设备"}), 400
    if not UserService().user_owns_device(user.id, device_id):
        return jsonify({"ok": False, "error": "设备不属于当前账号"}), 403
    if not delete_voice_profile(profile_id, device_id=device_id):
        return jsonify({"ok": False, "error": "声纹档案不存在"}), 404
    return jsonify({"ok": True})


@router.put("/api/voice-profiles/{profile_id}")
@router.patch("/api/voice-profiles/{profile_id}")
@access('user')
def api_update_voice_profile(request: Request, user: RequireUser, profile_id: int):
    device_id = str(request.query_params.get("device_id") or get_current_device_id(request) or "").strip()
    if not device_id:
        return jsonify({"ok": False, "error": "请先选择设备"}), 400
    if not UserService().user_owns_device(user.id, device_id):
        return jsonify({"ok": False, "error": "设备不属于当前账号"}), 403
    payload = get_json(request, silent=True) or {}
    name = str(payload.get("name") or "").strip()
    if not name:
        return jsonify({"ok": False, "error": "name 不能为空"}), 400
    try:
        profile = update_voice_profile_name(profile_id, name, device_id=device_id)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    if profile is None:
        return jsonify({"ok": False, "error": "声纹档案不存在"}), 404
    return jsonify({"ok": True, "profile": profile})


def _require_owned_device_id(request: Request, user) -> tuple[str | None, tuple | None]:
    device_id = str(request.query_params.get("device_id") or get_current_device_id(request) or "").strip()
    if not device_id:
        return None, (jsonify({"ok": False, "error": "请先选择设备"}), 400)
    if not UserService().user_owns_device(user.id, device_id):
        return None, (jsonify({"ok": False, "error": "设备不属于当前账号"}), 403)
    return device_id, None


@router.get("/api/people")
@access("user")
def api_people(request: Request, user: RequireUser):
    from deskbot_server.service.people_service import directory

    did, err = _require_owned_device_id(request, user)
    if err:
        return err
    return jsonify({"ok": True, **directory(did)})


@router.post("/api/people")
@access("user")
def api_manage_people(request: Request, user: RequireUser):
    from deskbot_server.service.people_service import manage

    did, err = _require_owned_device_id(request, user)
    if err:
        return err
    data = get_json(request, silent=True)
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "请检查人物信息"}), 400
    try:
        return jsonify({"ok": True, "person_id": manage(did, data)})
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@router.post("/api/memory/profiles")
@access('user')
def api_create_memory_profile(request: Request, user: RequireUser):
    device_id, err = _require_owned_device_id(request, user)
    if err:
        return err
    data = get_json(request, silent=True)
    try:
        if not isinstance(data, dict):
            raise ValueError("请输入姓名")
        return jsonify({"ok": True, "person": ensure_person(device_id, data.get("name"))})
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@router.get("/api/memories")
@access('user')
def api_list_memories(request: Request, user: RequireUser):
    device_id, err = _require_owned_device_id(request, user)
    if err:
        return err
    assert device_id is not None
    try:
        limit, offset = int(request.query_params.get("limit", "100")), int(request.query_params.get("offset", "0"))
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("分页参数无效")
        entries = list_memory_for_device(device_id, person_id=request.query_params.get("person_id"),
                                         query=request.query_params.get("query", ""))
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    page = entries[offset:offset + limit]
    return jsonify({"ok": True, "device_id": device_id, "memories": page, "count": len(page), "total": len(entries),
                    "has_more": offset + limit < len(entries), "people": list_people(device_id), "sections": list(SECTIONS)})


@router.get("/api/memories/{entry_id}")
@access('user')
def api_get_memory(request: Request, user: RequireUser, entry_id: str):
    device_id, err = _require_owned_device_id(request, user)
    if err:
        return err
    assert device_id is not None
    entry = get_memory(entry_id, device_id=device_id)
    if entry is None:
        return jsonify({"ok": False, "error": "记忆不存在"}), 404
    return jsonify({"ok": True, "memory": entry})


@router.get("/api/memory/people/{person_id}")
@access('user')
def api_memory_person_read(request: Request, user: RequireUser, person_id: str):
    device_id, err = _require_owned_device_id(request, user)
    if err:
        return err
    try:
        return jsonify({"ok": True, "person": read_person(device_id, person_id, include_history=True)})
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@router.post("/api/memory/people/{person_id}/entries")
@access('user')
def api_manage_memory_entry(request: Request, user: RequireUser, person_id: str):
    from deskbot_server.service.conversation_service import conversation_status

    device_id, err = _require_owned_device_id(request, user)
    if err:
        return err
    data = get_json(request, silent=True)
    if not isinstance(data, dict) or type(data.get("version")) is not int:
        return jsonify({"ok": False, "error": "需要当前档案版本"}), 400
    try:
        action = data.get("action")
        entry_id = data.get("entry_id")
        if entry_id is not None and (not isinstance(entry_id, str) or not entry_id):
            raise ValueError("条目编号无效")
        if action == "save":
            result = update_person(device_id, person_id, section=data.get("section"), text=data.get("text"),
                                   entry_id=entry_id, expected_version=data["version"],
                                   expires_at=data.get("expires_at"), permanent=data.get("permanent") is True,
                                   importance=data.get("importance", 3),
                                   allow_sensitive=conversation_status(device_id)["agent"]["memory_sensitive"])
        elif action in ("complete", "delete", "clear"):
            if action == "clear" and data.get("confirm") != person_id:
                raise ValueError("请确认清空范围")
            result = manage_entries(device_id, person_id, [entry_id] if entry_id else [],
                                    action=action, expected_version=data["version"])
        elif action == "bind":
            bind_identity(device_id,data.get("mode"),data.get("profile_id"),person_id,previous=data.get("previous"))
            result = {}
        else:
            raise ValueError("未知操作")
        return jsonify({"ok": True, **result})
    except MemoryVersionConflict as exc:
        return jsonify({"ok": False, "error": str(exc)}), 409
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@router.post("/api/scheduled-tasks")
@router.patch("/api/scheduled-tasks/{task_id}")
@access("user")
def api_save_reminder(request: Request, user: RequireUser, task_id: str | None = None):
    did, error = _require_owned_device_id(request, user)
    if error:
        return error
    data = get_json(request, silent=True)
    allowed = {"description", "task_kind", "run_at", "cron", "enabled"}
    if not isinstance(data, dict) or not data or set(data) - allowed:
        return jsonify({"ok": False, "error": "提醒参数不正确"}), 400
    if any(type(v) is not (bool if k == "enabled" else str) for k, v in data.items()):
        return jsonify({"ok": False, "error": "提醒参数类型不正确"}), 400
    try:
        if request.method == "POST":
            if "enabled" in data or not data.get("description") or not data.get("task_kind"):
                raise ValueError("请填写提醒类型和内容")
            item = create_scheduled_task(did, **data)
        else:
            item = update_scheduled_task(task_id, device_id=did, **data)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    if not item:
        return jsonify({"ok": False, "error": "提醒不存在"}), 404
    return jsonify({"ok": True, "task": item})


@router.post("/api/scheduled-tasks/{task_id}/preview")
@access("user")
async def api_preview_reminder(request: Request, user: RequireUser, task_id: str):
    from deskbot_server.controller.runtime import get_runtime
    from deskbot_server.utils.async_helpers import run_blocking

    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        return jsonify({"ok": False, "error": "试播请求需要 JSON"}), 415
    did, error = await run_blocking(_require_owned_device_id, request, user)
    if error:
        return error
    item = await run_blocking(get_scheduled_task, task_id, device_id=did)
    if not item:
        return jsonify({"ok": False, "error": "提醒不存在"}), 404
    scheduler = get_runtime().scheduler
    if not scheduler:
        return jsonify({"ok": False, "error": "提醒服务未启用"}), 409
    result = await scheduler.preview(item)
    if not result.get("ok"):
        return jsonify({"ok": False, "error": result.get("error") or "设备未确认播完"}), 409
    return jsonify({"ok": True})


@router.delete("/api/scheduled-tasks/{task_id}")
@access('user')
def api_delete_scheduled_task(request: Request, user: RequireUser, task_id: str):
    device_id = str(request.query_params.get("device_id") or get_current_device_id(request) or "").strip()
    if not device_id:
        return jsonify({"ok": False, "error": "请先选择设备"}), 400
    if not UserService().user_owns_device(user.id, device_id):
        return jsonify({"ok": False, "error": "设备不属于当前账号"}), 403
    try:
        removed = delete_scheduled_task(task_id, device_id=device_id)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 409
    if not removed:
        return jsonify({"ok": False, "error": "任务不存在"}), 404
    return jsonify({"ok": True})


# ----- 米家 IoT -----


@router.get("/api/miot/status")
@access('user')
def api_miot_status(request: Request, user: RequireUser):
    device_id, err = _require_owned_device_id(request, user)
    if err:
        return err
    assert device_id is not None
    ok_sdk, sdk_err = miot_sdk_available()
    if not ok_sdk:
        return jsonify({"ok": False, "error": sdk_err, "sdk_ok": False}), 503
    refresh = str(request.query_params.get("refresh") or "").strip().lower() in ("1", "true", "yes")
    try:
        status = get_status(device_id, refresh=refresh)
    except Exception as exc:
        return jsonify({"ok": False, **error_payload(exc)}), 400
    homes = load_homes_cache(device_id)
    return jsonify(
        {
            "ok": True,
            "sdk_ok": True,
            "device_id": device_id,
            "status": status,
            "homes": homes,
            "device_count": homes.get("device_count") or len(homes.get("devices") or []),
            "scene_count": homes.get("scene_count") or len(homes.get("scenes") or []),
        }
    )


@router.post("/api/miot/bind-url")
@access('user')
def api_miot_bind_url(request: Request, user: RequireUser):
    device_id, err = _require_owned_device_id(request, user)
    if err:
        return err
    assert device_id is not None
    ok_sdk, sdk_err = miot_sdk_available()
    if not ok_sdk:
        return jsonify({"ok": False, "error": sdk_err}), 503
    try:
        url = get_bind_url(device_id)
    except Exception as exc:
        return jsonify({"ok": False, **error_payload(exc)}), 400
    return jsonify(
        {
            "ok": True,
            "auth_url": url,
            "hint": (
                "请在浏览器打开授权链接并登录小米账号。"
                "授权完成后会进入「小米账号授权完成」页面，"
                "点击「复制授权码」，回到本页粘贴即可（也可粘贴完整回调 URL）。"
            ),
        }
    )


@router.post("/api/miot/authorize")
@access('user')
def api_miot_authorize(request: Request, user: RequireUser):
    device_id, err = _require_owned_device_id(request, user)
    if err:
        return err
    assert device_id is not None
    payload = get_json(request, silent=True) or {}
    code = str(payload.get("code") or "").strip()
    state = str(payload.get("state") or "").strip()
    callback = str(payload.get("callback_url") or payload.get("url") or payload.get("payload") or "").strip()
    try:
        if code and state:
            auth_code, auth_state = code, state
        elif callback:
            auth_code, auth_state = parse_auth_payload(callback)
        else:
            raise ValueError("请粘贴授权回调完整 URL，或提供 code 与 state")
        result = authorize_and_sync(device_id, auth_code, auth_state)
    except Exception as exc:
        return jsonify({"ok": False, **error_payload(exc)}), 400
    return jsonify(result)


@router.post("/api/miot/sync")
@access('user')
def api_miot_sync(request: Request, user: RequireUser):
    device_id, err = _require_owned_device_id(request, user)
    if err:
        return err
    assert device_id is not None
    try:
        homes = sync_homes(device_id)
        status = get_status(device_id, refresh=True)
    except Exception as exc:
        import logging

        logging.getLogger("deskbot-server").exception("[miot] sync failed device_id=%s", device_id)
        return jsonify({"ok": False, **error_payload(exc)}), 400
    return jsonify(
        {
            "ok": True,
            "status": status,
            "homes": homes,
            "device_count": homes.get("device_count"),
            "scene_count": homes.get("scene_count"),
        }
    )


@router.post("/api/miot/unbind")
@access('user')
def api_miot_unbind(request: Request, user: RequireUser):
    device_id, err = _require_owned_device_id(request, user)
    if err:
        return err
    assert device_id is not None
    try:
        miot_unbind(device_id)
    except Exception as exc:
        return jsonify({"ok": False, **error_payload(exc)}), 400
    return jsonify({"ok": True})


@router.get("/api/miot/homes")
@access('user')
def api_miot_homes(request: Request, user: RequireUser):
    device_id, err = _require_owned_device_id(request, user)
    if err:
        return err
    assert device_id is not None
    homes = load_homes_cache(device_id)
    return jsonify({"ok": True, "homes": homes})


ENDPOINTS = {
    "app.update_profile_post": "/app/settings/profile",
    "app.change_password_post": "/app/settings/password",
    "app.api_list_devices": "/app/api/devices",
    "app.api_bind_device": "/app/api/devices",
    "app.api_select_device": "/app/api/devices/select",
    "app.api_unbind_device": "/app/api/devices/{device_id}",
    "app.api_clear_device_data": "/app/api/devices/{device_id}/data",
    "app.api_list_scheduled_tasks": "/app/api/scheduled-tasks",
    "app.api_list_face_profiles": "/app/api/face-profiles",
    "app.api_delete_face_profile": "/app/api/face-profiles/{profile_id}",
    "app.api_update_face_profile": "/app/api/face-profiles/{profile_id}",
    "app.api_list_voice_profiles": "/app/api/voice-profiles",
    "app.api_delete_voice_profile": "/app/api/voice-profiles/{profile_id}",
    "app.api_update_voice_profile": "/app/api/voice-profiles/{profile_id}",
    "app.api_list_memories": "/app/api/memories",
    "app.api_get_memory": "/app/api/memories/{entry_id}",
    "app.api_delete_scheduled_task": "/app/api/scheduled-tasks/{task_id}",
    "app.api_miot_status": "/app/api/miot/status",
    "app.api_miot_bind_url": "/app/api/miot/bind-url",
    "app.api_miot_authorize": "/app/api/miot/authorize",
    "app.api_miot_sync": "/app/api/miot/sync",
    "app.api_miot_unbind": "/app/api/miot/unbind",
    "app.api_miot_homes": "/app/api/miot/homes",
}
