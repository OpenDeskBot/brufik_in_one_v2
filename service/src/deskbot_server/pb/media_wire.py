"""Fixed, connection-scoped PB media encoding (network byte order).

Control and first audio remain PB JSON; only pure continuation audio uses the
24-byte envelope. ACKs use 32 bytes. Neither receipt nor playback is inferred
from the other. See docs/esp32_pb_protocol.md for the byte layout.
"""

from __future__ import annotations

import struct
from collections import OrderedDict

from deskbot_server.service.application.asr_chat_uplink import PackedFrame, parse_packed_frame

MEDIA_PROFILE = 2
MIC_FRAMES = 2
MAGIC = b"DB\x01"
AUDIO_HEADER = struct.Struct("!2sBBIIIHHI")
ACK_HEADER = struct.Struct("!2sBBIIIIIHBBI")
ACK_TYPES = (None, "pb_end", "pb_credit", "pb_audio_end", "pb_started", "pb_progress", "pb_cancelled", "pb_error")
MAX_MEDIA = 256 * 1024 - AUDIO_HEADER.size
META_KEYS = ("pb_ver", "level", "stream", "sr", "fmt", "ch")


class MediaWire:
    """One instance per main WS generation; maps bounded epochs to request IDs."""

    def __init__(self):
        self.mic = 0
        self.barge_pcm = False
        self.epochs: OrderedDict[int, tuple[str, int]] = OrderedDict()
        self.meta: tuple | None = None
        self.uplink_idx = -1

    def downlink(self, payload: dict, binaries: list[bytes]) -> tuple[dict, bytes | None]:
        p = dict(payload)
        epoch, idx = p.get("epoch", 0), p.get("idx", 0)
        if epoch:
            old = self.epochs.get(epoch)
            if old and old[0] != p["req"]:
                raise ValueError("epoch reused for a different request")
            self.epochs[epoch] = (p["req"], max(idx, old[1] if old else 0))
            while len(self.epochs) > 64:
                self.epochs.popitem(last=False)
        metadata = tuple(p.get(k) for k in META_KEYS)
        identity = (p.get("req"), epoch)
        continuation = (
            p.get("stream")
            and p.get("type") in ("pb_chunk", "pb_end")
            and self.meta is not None
            and self.meta[0] == identity
            and all(k not in p or p[k] == v for k, v in zip(META_KEYS, self.meta[1], strict=True))
        )
        audio = p.get("audio") or {}
        if (
            continuation
            and p.get("type") == "pb_chunk"
            and p.get("stream")
            and len(binaries) == 1
            and not p.get("anim")
            and not p.get("servo")
            and "volume" not in p
            and not p.get("anim_version")
            and 0 < len(binaries[0]) <= MAX_MEDIA
            and len(binaries[0]) == audio.get("next_bin_len")
            and 0 < p.get("chunk_ms", 0) <= 65535
            and 0 <= audio.get("frames", 0) <= 65535
        ):
            return p, AUDIO_HEADER.pack(
                b"DB", 1, 1, epoch, idx, p["pts_ms"], p["chunk_ms"], audio.get("frames", 0), len(binaries[0])
            ) + binaries[0]
        if continuation:
            for key in META_KEYS:
                p.pop(key, None)
        # Only a full head establishes metadata; no inheritance across requests.
        if payload.get("type") in ("pb_start", "pb_single"):
            self.meta = (identity, metadata)
        return p, None

    def uplink(self, raw: bytes) -> PackedFrame | None:
        if raw[:2] != b"DB":
            frame = parse_packed_frame(raw)
            if not frame or frame.bin:
                return None
            kind = frame.doc.get("type")
            if kind == "rom_result" or (kind == "pb_ack" and not frame.doc.get("epoch")):
                return frame
            return None
        if raw[:3] != MAGIC or len(raw) < 4:
            return None
        if raw[3] in (2, 4):
            if not self.mic or not AUDIO_HEADER.size < len(raw) <= AUDIO_HEADER.size + 4096:
                return None
            _, _, _, epoch, idx, pts, duration, frames, size = AUDIO_HEADER.unpack_from(raw)
            media = raw[AUDIO_HEADER.size:]
            if (epoch != self.mic or idx <= self.uplink_idx or frames != MIC_FRAMES
                    or duration != frames * 20 or size != len(media)):
                return None
            pcm = raw[3] == 4
            if pcm:
                if not self.barge_pcm or size != duration * 16:
                    return None
            else:
                pos = 0
                for _ in range(frames):
                    n = int.from_bytes(media[pos:pos+2], "big")
                    pos += 2 + n
                    if not 1 <= n <= 256 or pos > size:
                        return None
                if pos != size:
                    return None
            self.uplink_idx = idx
            return PackedFrame(dict(type="audio", codec="s16le" if pcm else "opus",
                                    sr=8000 if pcm else 16000, ch=1, frames=frames,
                                    pts_ms=pts), size, media)
        if raw[3] == 3 and len(raw) == ACK_HEADER.size:
            _, _, _, epoch, idx, played, buffered, device, space, code, flags, wait = ACK_HEADER.unpack(raw)
            stream = self.epochs.get(epoch)
            if not stream or not code or code >= len(ACK_TYPES) or flags & ~1 or idx > stream[1] or idx > 0x7FFFFFFF:
                return None
            p = dict(
                type="pb_ack",
                req=stream[0],
                epoch=epoch,
                idx=idx,
                ack_type=ACK_TYPES[code],
                buffered_ms=buffered,
                device_ms=device,
                space=space,
            )
            if flags & 1:
                p["played_ms"] = played
                if ACK_TYPES[code] != "pb_credit":
                    p["queue_wait_ms"] = wait
            return PackedFrame(p)
        return None
