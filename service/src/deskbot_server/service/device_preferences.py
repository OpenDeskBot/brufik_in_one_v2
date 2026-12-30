"""设备偏好校验与原子更新；Controller 只传入参数并转换响应。"""

import json

from deskbot_server.dao import device_mapper
from deskbot_server.db.transaction import transaction
from deskbot_server.model.device_preferences import DevicePreferenceUpdate


def preferences(device_id):
    row = device_mapper.get_by_device_id(device_id) if device_id else None
    try:
        params = json.loads(row.conversation_param or "{}") if row else {}
    except (TypeError, ValueError):
        params = {}
    return {
        "duplex": "half" if isinstance(params, dict) and params.get("duplex") == "half" else "full",
        "asr_auto_reply": bool(row.auto_reply) if row else True,
        "camera_servo_auto_mode": device_mapper.normalize_camera_servo_auto_mode(row.servo_mode) if row else "follow",
    }


def update_preferences(device_id, *, asr_auto_reply=None, camera_servo_auto_mode=None, duplex=None):
    if not device_id:
        raise ValueError("请先选择设备")
    changes = DevicePreferenceUpdate.from_values(
        asr_auto_reply=asr_auto_reply, camera_servo_auto_mode=camera_servo_auto_mode, duplex=duplex
    ).values
    writers = {
        "duplex": device_mapper.update_duplex,
        "asr_auto_reply": device_mapper.update_auto_reply,
        "camera_servo_auto_mode": device_mapper.update_servo_mode,
    }
    if changes.get("asr_auto_reply") is False:
        changes["camera_servo_auto_mode"] = ""
    with transaction() as tx:
        for field, value in changes.items():
            writers[field](device_id, value, transaction=tx)
    return preferences(device_id)
