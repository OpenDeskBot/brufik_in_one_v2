"""设备偏好校验与原子更新；Controller 只传入参数并转换响应。"""

from deskbot_server.dao import device_mapper
from deskbot_server.db.transaction import transaction
from deskbot_server.model.device_preferences import DevicePreferenceUpdate


def preferences(device_id):
    row = device_mapper.get_by_device_id(device_id) if device_id else None
    return {
        "asr_auto_reply": bool(row.auto_reply) if row else True,
        "idle_mode": row.idle_mode if row else "full",
        "camera_servo_auto_mode": device_mapper.normalize_camera_servo_auto_mode(row.servo_mode) if row else "",
    }


def update_preferences(device_id, *, asr_auto_reply=None, idle_mode=None, camera_servo_auto_mode=None):
    if not device_id:
        raise ValueError("请先选择设备")
    changes = DevicePreferenceUpdate.from_values(
        asr_auto_reply=asr_auto_reply, idle_mode=idle_mode, camera_servo_auto_mode=camera_servo_auto_mode
    ).values
    writers = {
        "asr_auto_reply": device_mapper.update_auto_reply,
        "idle_mode": device_mapper.update_idle_mode,
        "camera_servo_auto_mode": device_mapper.update_servo_mode,
    }
    if changes.get("asr_auto_reply") is False:
        changes["camera_servo_auto_mode"] = ""
    with transaction() as tx:
        for field, value in changes.items():
            writers[field](device_id, value, transaction=tx)
    return preferences(device_id)
