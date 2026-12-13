"""上行 Opus 解码：统一使用带长度前缀的帧。"""

from __future__ import annotations

import struct

import opuslib_next

_OPUS_LP_HDR = struct.Struct("!H")


def opus_frame_samples(sample_rate: int) -> int:
    """20 ms @ sample_rate（与固件/编码器一致）。"""
    return max(int(sample_rate) // 50, 120)


def decode_opus_batch(
    decoder: opuslib_next.Decoder, payload: bytes, *, sample_rate: int, opus_frames: int
) -> bytes:
    """每个 20ms Opus 帧都带两字节大端长度。"""
    if not payload or not opus_frames or opus_frames < 1:
        raise ValueError("missing Opus frames")
    frame_samples = opus_frame_samples(sample_rate)
    pcm_parts: list[bytes] = []
    offset = 0
    for i in range(opus_frames):
        if offset + _OPUS_LP_HDR.size > len(payload):
            raise ValueError(f"opus batch frame {i}: missing length header")
        (frame_len,) = _OPUS_LP_HDR.unpack_from(payload, offset)
        offset += _OPUS_LP_HDR.size
        if frame_len <= 0 or offset + frame_len > len(payload):
            raise ValueError(f"opus batch frame {i}: invalid length {frame_len} (remaining={len(payload) - offset})")
        pcm = decoder.decode(payload[offset : offset + frame_len], frame_samples)
        if len(pcm) != frame_samples * 2:
            raise ValueError("expected a 20ms Opus frame")
        pcm_parts.append(pcm)
        offset += frame_len
    if offset != len(payload):
        raise ValueError(f"opus batch trailing bytes: {len(payload) - offset}")
    return b"".join(pcm_parts)
