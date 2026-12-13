"""机器人设置：外部实时会话与独立感知服务。"""

from __future__ import annotations

from fastapi import APIRouter, Request

from deskbot_server.controller.decorators import access
from deskbot_server.dao.device_mapper import get_by_device_id
from deskbot_server.service.device_preferences import preferences, update_preferences
from deskbot_server.service.device_ws_service import DeviceWsService
from deskbot_server.service.robot_capability import CapabilityError, RobotCapabilityService
from deskbot_server.web.deps import RequireUser
from deskbot_server.web.pages import page
from deskbot_server.web.session_device import get_current_device_id
from deskbot_server.web.view_helpers import ViewAPIRoute, get_json, jsonify, render_template

router = APIRouter(route_class=ViewAPIRoute, tags=["robot_settings"])


def _svc() -> RobotCapabilityService:
    return RobotCapabilityService()


@router.get("/robot-settings")
@access('user')
@page('app2c/robot_settings.html')
def robot_settings_page(request: Request, user: RequireUser):
    return render_template(request, "app2c/robot_settings.html", active_nav="robot_settings")


@router.get("/api/robot-settings")
@access('user')
def api_robot_settings_status(request: Request, user: RequireUser):
    try:
        device_id = get_current_device_id(request)
        status = _svc().get_external_status(device_id)
        status["behavior"] = _behavior(preferences(device_id))
        from deskbot_server.service.conversation_service import conversation_status
        status["conversation"] = conversation_status(device_id)
        return jsonify({"ok": True, **status})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@router.get("/api/robot-settings/speaker")
@access('user')
def api_speaker_status(request: Request, user: RequireUser):
    device_id = get_current_device_id(request)
    device = get_by_device_id(device_id) if device_id else None
    hub = DeviceWsService.instance()
    entry = hub._devices.get(device_id) if hub and device else None
    online = bool(entry and entry.ws is not None and not entry.stopped)
    return jsonify({
        "online": online,
        "ready": online and entry.link is not None,
        "volume": device.volume if device else None,
    })


def _behavior(settings):
    return {
        "auto_reply": settings["asr_auto_reply"],
        "follow_mode": settings["camera_servo_auto_mode"],
        "idle_mode": settings["idle_mode"],
    }


@router.post("/api/robot-settings/behavior")
@access('user')
async def api_robot_settings_behavior(request: Request, user: RequireUser):
    """原子保存行为设置，待机和跟随变化无需重建语音会话。"""
    body = get_json(request) or {}
    device_id = get_current_device_id(request)
    if not device_id:
        return jsonify({"ok": False, "error": "请先在顶栏选择设备"}), 400
    if not isinstance(body, dict) or not body or body.keys() - {"auto_reply", "follow_mode", "idle_mode"}:
        return jsonify({"ok": False, "error": "请指定 auto_reply、follow_mode 或 idle_mode"}), 400
    if "auto_reply" in body and not isinstance(body["auto_reply"], bool):
        return jsonify({"ok": False, "error": "invalid auto_reply"}), 400
    if "follow_mode" in body and body["follow_mode"] not in ("", "follow", "follow_frontal", "gaze"):
        return jsonify({"ok": False, "error": "invalid follow_mode"}), 400
    if "idle_mode" in body and body["idle_mode"] is None:
        return jsonify({"ok": False, "error": "invalid idle_mode"}), 400
    try:
        settings = update_preferences(device_id, asr_auto_reply=body.get("auto_reply"),
                                      camera_servo_auto_mode=body.get("follow_mode"), idle_mode=body.get("idle_mode"))
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    hub = DeviceWsService.instance()
    entry = hub._devices.get(device_id) if hub else None
    if entry and entry.link:
        entry.link.follow = bool(settings["camera_servo_auto_mode"])
        entry.link.idle_mode = settings["idle_mode"]
        entry.link.refresh(restart="auto_reply" in body)
    return jsonify({"ok": True, "behavior": _behavior(settings)})


@router.post("/api/robot-settings/conversation")
@access('user')
async def api_robot_settings_conversation(request: Request, user: RequireUser):
    from deskbot_server.service.conversation_service import save_conversation
    try:
        status = await save_conversation(get_current_device_id(request), get_json(request) or {})
        return jsonify({"ok": True, "conversation": status})
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@router.patch("/api/robot-settings/agent")
@access('user')
async def api_agent_preferences(request: Request, user: RequireUser):
    from deskbot_server.service.conversation_service import save_agent_preferences
    try:
        agent = await save_agent_preferences(get_current_device_id(request), get_json(request))
        return jsonify({"ok": True, "agent": agent})
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@router.put("/api/robot-settings/provider-key")
@access('user')
async def api_provider_key(request: Request, user: RequireUser):
    from deskbot_server.service.conversation_service import save_conversation
    try:
        status = await save_conversation(get_current_device_id(request), get_json(request) or {}, key_only=True)
        return jsonify({"ok": True, "conversation": status})
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@router.get("/api/robot-settings/flecket-models")
@access('user')
async def api_flecket_models(user: RequireUser):
    from deskbot_server.client.flecket_catalog import load_models
    try:
        return jsonify({"models": await load_models()})
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 502


@router.post("/api/robot-settings/face")
@access('user')
def api_robot_settings_apply_face(request: Request, user: RequireUser):
    """人脸识别能力切换：none=不识别；insightface=外部独立服务（config.yaml 真源，保存即生效）。"""
    body = get_json(request) or {}
    try:
        svc = _svc()
        svc.apply_face(str(body.get("mode") or ""))
        status = svc.get_external_status(get_current_device_id(request))
        return jsonify({"ok": True, **status})
    except CapabilityError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@router.post("/api/robot-settings/voiceprint")
@access('user')
def api_robot_settings_apply_voiceprint(request: Request, user: RequireUser):
    """声纹识别能力切换：none=不识别；vpr=外部 wespeaker 独立服务（config.yaml 真源，保存即生效）。"""
    body = get_json(request) or {}
    try:
        svc = _svc()
        svc.apply_voiceprint(str(body.get("mode") or ""))
        status = svc.get_external_status(get_current_device_id(request))
        return jsonify({"ok": True, **status})
    except CapabilityError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


ENDPOINTS = {"robot_settings.page": "/robot-settings"}
