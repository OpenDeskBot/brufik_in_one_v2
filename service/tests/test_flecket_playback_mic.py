import asyncio
import json
import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock

import opuslib_next
import pytest

from deskbot_server.pb.media_wire import MediaWire
from deskbot_server.service.moss_live_service import DeviceLink, MossLiveBridge
from deskbot_server.utils.ws_utils import WsUtils


@pytest.mark.parametrize("provider,barge", [("flecket", True), ("flecket", False), ("moss-live", False)])
def test_ready_link_keeps_aec_even_when_barge_in_is_enabled(monkeypatch, provider, barge):
    entry = SimpleNamespace(device_id="aec-test", generation=1, media_wire=MediaWire())
    link = DeviceLink(None, object(), entry)
    config = SimpleNamespace(allow_barge_in=barge)
    link.bridge = SimpleNamespace(provider=provider, client=SimpleNamespace(config=config))
    link.status, link.reload, link.mic = "ready", False, 7
    monkeypatch.setattr(link, "_camera_interval", lambda: 0)
    send = AsyncMock(return_value=True)
    monkeypatch.setattr(WsUtils, "safe_send", send)
    asyncio.run(link.publish())
    state = json.loads(send.await_args.args[1])
    assert state["barge_pcm"] is False
    assert state["mic"] == link.wire.mic == 7
    assert config.allow_barge_in is barge


def test_flecket_rejects_raw_playback_mic_and_accepts_processed_opus():
    bridge = MossLiveBridge.__new__(MossLiveBridge)
    bridge.ready = True
    bridge.provider = "flecket"
    bridge.client = SimpleNamespace(config=SimpleNamespace(allow_barge_in=True))
    bridge.audio_queue = asyncio.Queue(maxsize=4)
    bridge.decoder = opuslib_next.Decoder(16000, 1)
    doc = {"codec": "s16le", "frames": 2, "ch": 1, "sr": 8000}
    with pytest.raises(ValueError):
        bridge.offer_audio(doc, struct.pack("<320h", *([2200] * 320)))
    assert bridge.audio_queue.empty()

    encoder = opuslib_next.Encoder(16000, 1, opuslib_next.APPLICATION_AUDIO)
    packets = [encoder.encode(bytes(640), 320) for _ in range(2)]
    batch = b"".join(struct.pack("!H", len(packet)) + packet for packet in packets)
    bridge.offer_audio({**doc, "codec": "opus", "sr": 16000}, batch)
    assert bridge.audio_queue.qsize() == 2
    for _ in range(2):
        frame = struct.unpack("<320h", bridge.audio_queue.get_nowait())
        assert max(map(abs, frame)) < 10
