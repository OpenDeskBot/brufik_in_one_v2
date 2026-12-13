"""USB maintenance on the developer's browser, never on the HTTP host."""
from fastapi import APIRouter, Request

from deskbot_server.auth.permissions import RequireDeveloper
from deskbot_server.controller.decorators import access
from deskbot_server.service import device_maintenance as maintenance
from deskbot_server.utils.async_helpers import run_blocking
from deskbot_server.web.pages import page
from deskbot_server.web.view_helpers import ViewAPIRoute, get_json, jsonify, render_template

router = APIRouter(route_class=ViewAPIRoute, tags=["maintenance"])
ENDPOINTS = {"maintenance.page": "/device-maintenance"}


@router.get("/device-maintenance")
@access("developer")
@page("app2c/device_maintenance.html")
def maintenance_page(request: Request, user: RequireDeveloper):
    return render_template(request, "app2c/device_maintenance.html", active_nav="maintenance")


@router.get("/api/device-maintenance")
@access("developer")
def maintenance_settings(user: RequireDeveloper):
    return jsonify({"ok": True, **maintenance.settings()})


@router.post("/api/device-maintenance/{operation}")
@access("developer")
async def maintenance_operation(request: Request, operation: str, user: RequireDeveloper):
    data = get_json(request)
    if (not isinstance(data, dict) or request.headers.get("X-Deskbot-Maintenance") != "1"
            or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"):
        return jsonify({"ok": False, "error": "请从本站设备维护页提交操作"}), 400
    try:
        if operation == "auth":
            result = await run_blocking(maintenance.set_strict, data.get("strict"), user.id)
        elif operation == "inspect":
            result = await run_blocking(maintenance.inspect_device, *maintenance.identity(data))
        elif operation == "challenge":
            result = maintenance.challenge(user.id, data)
        elif operation == "complete":
            result = await maintenance.complete(user.id, data)
        else:
            return jsonify({"ok": False, "error": "未知维护操作"}), 404
        return jsonify({"ok": True, **result})
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@router.get("/api/device-maintenance/rom/{version}")
@access("developer")
def maintenance_rom(version: str, user: RequireDeveloper):
    from deskbot_server.web.rom_releases import maintenance_manifest

    try:
        return jsonify({"ok": True, **maintenance_manifest(version)})
    except (OSError, ValueError, KeyError):
        return jsonify({"ok": False, "error": "固件缺失、校验失败或分区布局不支持保留数据烧录"}), 400
