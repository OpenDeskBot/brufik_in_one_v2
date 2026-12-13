"""``/asr_chat`` 打包帧：``u32be(json_len) + json_utf8 + optional_binary``。

与固件 ``PackedFrame`` / ``parse_packed_frame`` / ``send_packed_bin`` 对称。
用于控制消息和带轨道的 PB 数据。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

# 与固件 ``DESKBOT_MAX_PACKED_JSON_LEN`` 对齐（TTS anim 音素帧易超 16KB）
_MAX_PACKED_JSON_LEN = 64 * 1024


@dataclass
class PackedFrame:
    """打包帧：已解析 JSON + 同帧 optional binary（media）。"""

    doc: dict[str, Any]
    bin_len: int = 0
    bin: bytes = b""


def pack_ws_downlink_frame(text: str, media: bytes | Sequence[bytes] | None = None) -> bytes:
    """下行单帧：``u32be(json_len) + json_utf8 + concat(media)``。"""
    raw = text.encode("utf-8")
    if not raw or len(raw) > _MAX_PACKED_JSON_LEN:
        raise ValueError(f"packed json_len invalid: {len(raw)}")
    if media is None:
        blob = b""
    elif isinstance(media, (bytes, bytearray, memoryview)):
        blob = bytes(media)
    else:
        blob = b"".join(bytes(b) for b in media if b)
    return len(raw).to_bytes(4, "big", signed=False) + raw + blob


def parse_packed_frame(data: bytes) -> PackedFrame | None:
    """解析打包 BIN 为 PackedFrame；失败返回 None。"""
    if data is None or len(data) < 4:
        return None
    json_len = int.from_bytes(data[0:4], "big", signed=False)
    if json_len == 0 or json_len > _MAX_PACKED_JSON_LEN:
        return None
    if 4 + json_len > len(data):
        return None
    if data[4:5] != b"{":
        return None
    try:
        text = data[4 : 4 + json_len].decode("utf-8")
        doc = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    media = data[4 + json_len :]
    return PackedFrame(doc=doc, bin_len=len(media), bin=media)
