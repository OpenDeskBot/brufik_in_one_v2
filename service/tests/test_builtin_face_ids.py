"""Built-in expression IDs survive PB model conversion and device capability gates."""
import asyncio
import json
from dataclasses import replace

import pytest

from deskbot_server.model.pb_seq import PbAnim, PbBlock, PbSeq, PbType
from deskbot_server.service.device_ws_service import DeviceWsService, _DeviceEntry


def test_face_id_round_trip_keeps_wire_small():
    block = PbBlock(type=PbType.SINGLE, req='face-test', chunk_ms=1000,
                    anim_id='curious', anim_version='test-version')
    wire = block.to_wire()
    assert 'anim' not in wire
    assert len(json.dumps(wire)) < 256
    assert PbBlock.from_wire(wire) == block
    assert PbSeq(req=block.req, entries=(block,)).total_chunk_ms == 1000
    assert 'chunk_ms' not in replace(block,chunk_ms=0).to_wire()


def test_rejects_obsolete_phoneme_tracks():
    with pytest.raises(ValueError, match="phoneme_id"):
        PbBlock.from_wire({"type":"pb_single", "req":"mouth", "anim":[{"phoneme_id":"a","ms":120}]})


@pytest.mark.parametrize('change', [
    dict(type=PbType.CHUNK), dict(idx=1), dict(stream=True), dict(binaries=(b'x',)),
    dict(anim=(PbAnim(elements={},ms=100),)),
])
def test_face_id_rejects_mixed_payloads(change):
    block = PbBlock(type=PbType.SINGLE, req='test', anim_id='curious')
    with pytest.raises(ValueError,match='standalone'):
        replace(block,**change).to_wire()


@pytest.mark.parametrize('version,accepted', [('old', False), ('v1', True)])
def test_send_checks_asset_version(monkeypatch, version, accepted):
    async def run():
        DeviceWsService.reset_instance()
        svc = DeviceWsService()
        entry = _DeviceEntry(device_id='face-device',ws=object(),anim_version=version)
        svc._devices[entry.device_id] = entry
        wires = []
        async def enqueue(entry,wire,binaries,**kwargs):
            wires.append(json.loads(wire))
            return True
        monkeypatch.setattr(svc,'_enqueue_dl',enqueue)
        block = PbBlock(type=PbType.SINGLE,req='face-test',anim_id='curious',anim_version='v1',chunk_ms=1000)
        assert await svc._do_send_to_device(entry.device_id,block) is accepted
        assert len(wires) == int(accepted)
        if accepted:
            assert wires[0]['anim_id'] == 'curious'
            assert 'anim' not in wires[0]
        assert svc._snapshot_entry(entry)['anim_version'] == version
    asyncio.run(run())
