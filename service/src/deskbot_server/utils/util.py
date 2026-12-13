"""杂项工具：异常格式化、时间戳、PB ACK 校验、请求 ID 生成。"""

from __future__ import annotations

import contextlib
import datetime as _dt
import json
import time
import traceback
import uuid
from typing import Any

__all__ = [
    "_format_ts",
    "_json_msg",
    "_ms_between",
    "_new_request_id",
    "_normalize_incoming_pb_ack",
    "format_exc_detail",
]


def format_exc_detail(exc: Exception) -> str:
    return "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))


def _ms_between(a: float | None, b: float | None) -> float | None:
    if a is None or b is None:
        return None
    return round((b - a) * 1000.0, 1)


def _format_ts(ts: float) -> str:
    try:
        return _dt.datetime.fromtimestamp(ts).astimezone().strftime("%Y-%m-%d %H:%M:%S %z")
    except Exception:
        return ""


def _normalize_incoming_pb_ack(data: dict[str, Any]) -> dict[str, Any] | None:
    """校验 ESP32 上行的 ``pb_ack``。"""
    if not isinstance(data, dict) or data.get("type") != "pb_ack":
        return None
    out: dict[str, Any] = {"type": "pb_ack"}
    r = data.get("req")
    out["req"] = r if isinstance(r, str) else ""
    try:
        out["idx"] = int(data["idx"])
    except Exception:
        out["idx"] = 0
    try:
        out["space"] = int(data.get("space", 0))
    except Exception:
        out["space"] = 0
    ack_type = data.get("ack_type", "")
    out["ack_type"] = ack_type if isinstance(ack_type, str) and ack_type in ("pb_end", "pb_credit", "pb_audio_end", "pb_started", "pb_progress", "pb_cancelled", "pb_error") else ""
    if not out["ack_type"] or not out["req"]:
        return None
    for key in ("epoch", "played_ms", "buffered_ms", "device_ms", "queue_wait_ms", "audio_space", "head_space", "display_space"):
        if key in data:
            with contextlib.suppress(ValueError, TypeError):
                out[key] = max(0, int(data[key]))
    if isinstance(data.get("error"), str):
        out["error"] = data["error"]
    return out


def _new_request_id() -> str:
    """生成 /asr_chat 每一轮的 request_id（短 uuid），用于跨阶段追踪。"""
    return uuid.uuid4().hex[:16]


def _json_msg(payload: dict) -> str:
    """为调试页面补充统一时间戳（秒，单调时钟），用于精确统计各阶段耗时。"""
    p = dict(payload)
    p.setdefault("t_mono", time.monotonic())
    return json.dumps(p)
