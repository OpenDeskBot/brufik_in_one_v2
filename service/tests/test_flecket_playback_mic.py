import asyncio
import struct
from types import SimpleNamespace

import opuslib_next
import pytest

from deskbot_server.service.moss_live_service import MossLiveBridge


@pytest.mark.parametrize("provider,barge", [("flecket", True), ("flecket", False), ("moss-live", True)])
def test_single_source_playback_microphone(provider, barge):
    bridge = MossLiveBridge.__new__(MossLiveBridge)
    bridge.ready = True
    bridge.provider = provider
    bridge.client = SimpleNamespace(config=SimpleNamespace(allow_barge_in=barge))
    bridge.audio_queue = asyncio.Queue(maxsize=4)
    doc = {"codec": "s16le", "frames": 2, "ch": 1, "sr": 8000}
    raw = struct.pack("<320h", *([2200] * 320))
    if provider != "flecket" or not barge:
        with pytest.raises(ValueError):
            bridge.offer_audio(doc, raw)
        assert bridge.audio_queue.empty()
        return
    bridge.offer_audio(doc, raw)
    for _ in range(2):
        frame = struct.unpack("<320h", bridge.audio_queue.get_nowait())
        assert max(abs(value - 2200) for value in frame) < 10
    encoder = opuslib_next.Encoder(16000, 1, opuslib_next.APPLICATION_AUDIO)
    packet = encoder.encode(bytes(640), 320)
    bridge.offer_audio({**doc, "codec": "opus", "sr": 16000}, (struct.pack("!H", len(packet))+packet)*2)
    assert bridge.audio_queue.qsize() == 2 and not bridge.was_pcm
