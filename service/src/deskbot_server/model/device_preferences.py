"""设备偏好请求的纯字段校验与转换。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class DevicePreferenceUpdate:
    values: dict[str, bool | str]

    @classmethod
    def from_values(cls, *, asr_auto_reply=None, idle_mode=None, camera_servo_auto_mode=None):
        values = {}
        if asr_auto_reply is not None:
            word = str(asr_auto_reply).strip().lower()
            if word not in ("1", "true", "yes", "on", "0", "false", "no", "off"):
                raise ValueError("invalid asr_auto_reply")
            values["asr_auto_reply"] = word in ("1", "true", "yes", "on")
        if idle_mode is not None:
            if idle_mode not in ("off", "face", "full"):
                raise ValueError("invalid idle_mode")
            values["idle_mode"] = idle_mode
        if camera_servo_auto_mode is not None:
            mode = str(camera_servo_auto_mode).strip().lower()
            if mode not in ("", "off", "none", "follow", "follow_frontal", "gaze"):
                raise ValueError("invalid camera_servo_auto_mode")
            values["camera_servo_auto_mode"] = "" if mode in ("off", "none") else mode
        return cls(values)
