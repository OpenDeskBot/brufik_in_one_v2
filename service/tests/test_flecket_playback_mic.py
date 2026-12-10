import asyncio
import struct
from types import SimpleNamespace
from unittest.mock import Mock

import opuslib_next
import pytest

from deskbot_server.service.moss_live_service import MossLiveBridge


@pytest.mark.parametrize("provider,barge,expected", [
    ("flecket", True, 2200), ("flecket", False, 0), ("moss-live", True, 0)
])
def test_negotiated_playback_microphone(provider, barge, expected):
    entry = SimpleNamespace(raw_preview_seen=False)
    bridge = SimpleNamespace(provider=provider, ready=True, device_id="test", client=Mock(),
                             hub=SimpleNamespace(_devices={"test": entry}),
                             decoder=opuslib_next.Decoder(16000, 1), uplink_pending=bytearray(),
                             audio_queue=asyncio.Queue(maxsize=4))
    bridge.client.config.allow_barge_in = barge
    encoder = opuslib_next.Encoder(16000, 1, opuslib_next.APPLICATION_AUDIO)
    packet = encoder.encode(bytes(640), 320)
    packets = (struct.pack("!H", len(packet)) + packet) * 2
    raw = struct.pack("<320h", *([2200] * 320))
    doc = {"codec": "opus", "frames": 2, "opus_bytes": len(packets), "raw_bytes": len(raw), "raw_sr": 8000}
    MossLiveBridge.offer_audio(bridge, doc, packets + raw)
    for _ in range(2):
        frame = struct.unpack("<320h", bridge.audio_queue.get_nowait())
        assert max(abs(value - expected) for value in frame) < 10
    assert entry.raw_preview_seen == (provider == "flecket" and barge)
