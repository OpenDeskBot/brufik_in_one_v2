"""Authenticated sockets, live settings, and independent upstream recovery."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from unittest.mock import AsyncMock

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from starlette.websockets import WebSocketDisconnect

from deskbot_server.dao import device_mapper
from deskbot_server.dao.conversation_mapper import set_conversation
from deskbot_server.service.camera_face_service import CameraFaceService
from deskbot_server.service.device_ws_service import DeviceWsService
from deskbot_server.service.moss_live_service import handle_moss_connection
from tests.test_controller_auth import _login, api_client as api_client
from deskbot_server.service.application.asr_chat_uplink import parse_packed_frame, pack_ws_downlink_frame
from tests.test_moss_live import FakeClient, until

HEADERS = {"Authorization": "Bearer test-provision"}
PATH = "/api/internal/devices/device-owner/key"
DEVICE = "device-owner"


def enroll(api_client, key):
    pub = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return api_client.put(PATH, json={"public_key":pub.hex()}, headers=HEADERS).json()


def answer(sock, key, channel, did=DEVICE, reset="", digits=6):
    challenge = sock.receive_json()
    assert challenge["type"] == "challenge" and challenge["profile"] == 2
    msg = f"deskbot/2|{channel}|{did}|{challenge['nonce']}|11|abc|{reset}".encode()
    r, s = utils.decode_dss_signature(key.sign(msg, ec.ECDSA(hashes.SHA256())))
    proof = {"type":"hello", "boot_id":11, "anim_version":"abc", "signature":f"{r:064x}{s:064x}"}
    proof["public_key"] = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint).hex()
    if digits:
        proof["claim_digits"] = digits
    if reset:
        proof["reset_id"] = reset
    sock.send_json(proof)
    return proof


def test_only_authenticated_peers_can_claim_or_replace_a_link(api_client, monkeypatch):
    monkeypatch.setenv("DESKBOT_FLECKET_PROVISIONING_TOKEN", "test-provision")
    device_mapper.set_auto_reply(DEVICE, False)
    key = ec.generate_private_key(ec.SECP256R1())
    assert api_client.delete(PATH).status_code == 401
    assert api_client.put(PATH, json={"public_key":"04"+"00"*64}, headers=HEADERS).status_code == 422
    assert enroll(api_client, key)["changed"]
    hub = DeviceWsService()
    path = "/asr_chat?device_id=" + DEVICE
    try:
        with api_client.websocket_connect(path) as sock:
            proof = answer(sock, key, "main")
            state = sock.receive_json()
            assert state["type"] == "state" and state["conversation"] == "disabled"
            assert not state["mic"] and not state["barge_pcm"] and not state["camera_ms"]
            generation = hub._devices[DEVICE].generation
            assert hub._devices[DEVICE].conversation_session is None
            _login(api_client, current_device_id=DEVICE)
            with ThreadPoolExecutor(max_workers=1) as pool:
                for tool, op in [("rom_volume", "volume"), ("stop_media", "stop_image")]:
                    request = pool.submit(api_client.post, "/api/device-media/control",
                                          json={"tool": tool, "arguments": {"action": "get"}})
                    api_client.portal.call(until, lambda: request.done() or hub._devices[DEVICE].rom_waiters)
                    assert not request.done(), request.result().text
                    cmd = parse_packed_frame(sock.receive_bytes()).doc
                    assert cmd["type"] == "rom_command" and cmd["op"] == op
                    receipt = dict(type="rom_result", id=cmd["id"], ok=True, status="completed", volume=53)
                    sock.send_bytes(pack_ws_downlink_frame(json.dumps(receipt)))
                    assert request.result(timeout=3).json()["ok"]
            assert device_mapper.get_by_device_id(DEVICE).volume == 53
            with api_client.websocket_connect(path) as second:
                second.receive_json()
                second.send_json(proof)
                with pytest.raises(WebSocketDisconnect) as err:
                    second.receive_json()
                assert err.value.code == 1008
            assert hub._devices[DEVICE].generation == generation
            assert not enroll(api_client, key)["changed"]
            with api_client.websocket_connect("/camera_uplink?device_id="+DEVICE) as camera:
                answer(camera, key, "main")
                with pytest.raises(WebSocketDisconnect):
                    camera.receive_json()
            with api_client.websocket_connect("/camera_uplink?device_id="+DEVICE) as camera:
                answer(camera, key, "camera")
                assert camera.receive_json()["channel"] == "camera"
                assert api_client.delete(PATH, headers=HEADERS).json()["changed"]
                for channel in [camera, sock]:
                    with pytest.raises(WebSocketDisconnect):
                        channel.receive_json()
                    channel.close()
                api_client.portal.call(until, lambda: not hub.is_device_online(DEVICE))
        with api_client.websocket_connect(path) as sock:
            answer(sock, key, "main")
            with pytest.raises(WebSocketDisconnect):
                sock.receive_json()
    finally:
        api_client.portal.call(hub.shutdown)


def test_recovery_switch_and_idle_camera_do_not_replace_rom(monkeypatch):
    class Rom:
        device_hello = {"boot_id":1, "anim_version":"abc"}
        def __init__(self):
            self.incoming, self.states = asyncio.Queue(), []
            self.close = AsyncMock()

        async def send(self, raw):
            self.states.append(json.loads(raw))

        def __aiter__(self):
            return self

        async def __anext__(self):
            await self.incoming.get()
            raise StopAsyncIteration

    async def run():
        from deskbot_server.service.device_identity_service import ensure_device_identity
        ensure_device_identity(DEVICE)
        set_conversation(DEVICE, "moss-live", "{}")
        DeviceWsService.reset_instance()
        CameraFaceService.reset_instance()
        hub, ws = DeviceWsService(), Rom()
        clients = []
        def client(config):
            c = FakeClient()
            if not clients:
                c.start = AsyncMock(side_effect=OSError("offline"))
            clients.append(c)
            return c
        monkeypatch.setattr("deskbot_server.service.moss_live_service.MossLiveClient", client)
        handler = asyncio.create_task(handle_moss_connection(hub, ws, DEVICE))
        try:
            await until(lambda: ws.states and ws.states[-1]["conversation"] == "error")
            link = hub._devices[DEVICE].link
            assert not link.wire.mic and not ws.close.called
            assert 0 < link.retry_at-asyncio.get_running_loop().time() <= 1.1
            await until(lambda: ws.states[-1]["mic"] == 1)
            assert len(clients)==2 and clients[0].closed
            assert ws.states[-1]["idle_mode"] == "full"
            assert link.wire.mic == 1 and len(clients) == 2 and not clients[1].closed
            device_mapper.set_auto_reply(DEVICE, False)
            link.refresh()
            await until(lambda: clients[1].closed)
            assert ws.states[-1]["conversation"]=="disabled" and not link.wire.mic
            await CameraFaceService().subscribe_video_stream("view", AsyncMock(), device_id=DEVICE)
            await until(lambda: ws.states[-1]["camera_ms"] == 500)
            await CameraFaceService().unsubscribe_video_stream("view")
            await until(lambda: not ws.states[-1]["camera_ms"])
            device_mapper.set_auto_reply(DEVICE, True)
            link.refresh()
            await until(lambda: ws.states[-1]["mic"] == 2)
            async def disconnect():
                raise ConnectionError("upstream dropped")
            link.bridge._spawn(disconnect())
            await until(lambda: clients[2].closed)
            assert not link.wire.mic and ws.states[-1]["conversation"] == "error"
            await until(lambda: ws.states[-1]["mic"] == 3)
            assert not ws.close.called and link is hub._devices[DEVICE].link
            assert [s["conversation"] for s in ws.states[:4]] == ["connecting","error","connecting","ready"]
        finally:
            ws.incoming.put_nowait(None)
            await asyncio.wait_for(handler, 4)
            await hub.shutdown()
    asyncio.run(run())

def test_absence_requires_fresh_detection(monkeypatch):
    from deskbot_server.service.application import face_snapshot_cache as cache
    device = "idle-test"
    try:
        assert not cache.recently_empty(device)
        cache.update_device_faces(device, [])
        assert cache.recently_empty(device)
        monkeypatch.setitem(cache._detect_ts, device, 1)
        assert not cache.recently_empty(device)
        cache.update_device_faces(device, [{"face_id": 11}])
        assert not cache.recently_empty(device)
    finally:
        cache.clear_device(device)


def test_idle_is_local_and_cannot_be_disabled_by_behavior_api(api_client, monkeypatch):
    from tests.test_controller_auth import _login

    monkeypatch.setenv("DESKBOT_FLECKET_PROVISIONING_TOKEN", "test-provision")
    device_mapper.set_auto_reply(DEVICE, False)
    key = ec.generate_private_key(ec.SECP256R1())
    assert enroll(api_client, key)["changed"]
    _login(api_client)
    hub = DeviceWsService()
    path = "/asr_chat?device_id=" + DEVICE
    try:
        with api_client.websocket_connect(path) as sock:
            answer(sock, key, "main")
            assert sock.receive_json()["idle_mode"] == "full"
            for mode in ("off", "face"):
                response = api_client.post("/api/robot-settings/behavior", headers={"X-Deskbot-Device": DEVICE},
                                           json={"idle_mode": mode})
                assert response.status_code == 400
                state = hub._devices[DEVICE].link.last_state
                assert state["idle_mode"] == "full" and not state["absent"]
                assert state["conversation"] == "disabled" and not state["mic"]
            sock.close()
            api_client.portal.call(until, lambda: not hub.is_device_online(DEVICE))
        with api_client.websocket_connect(path) as sock:
            answer(sock, key, "main")
            assert sock.receive_json()["idle_mode"] == "full"
            sock.close()
            api_client.portal.call(until, lambda: not hub.is_device_online(DEVICE))
    finally:
        api_client.portal.call(hub.shutdown)


@pytest.mark.parametrize("provider", ["flecket", "moss-live"])
def test_duplex_switch_keeps_session_and_survives_reconnect(api_client, monkeypatch, provider):
    monkeypatch.setenv("DESKBOT_FLECKET_PROVISIONING_TOKEN", "test-provision")
    monkeypatch.setattr("deskbot_server.service.moss_live_service.MossLiveClient", lambda config: FakeClient())
    key = ec.generate_private_key(ec.SECP256R1())
    assert enroll(api_client, key)["changed"]
    _login(api_client, current_device_id=DEVICE)
    params = {"api_key": "test-key", "flecket": {"allow_barge_in": True}, "camera": False}
    monkeypatch.setattr("deskbot_server.client.flecket_live.FlecketLiveClient", lambda config: FakeClient())
    set_conversation(DEVICE, provider, json.dumps(params))
    device_mapper.set_auto_reply(DEVICE, True)
    hub = DeviceWsService()
    path = "/asr_chat?device_id=" + DEVICE
    try:
        with api_client.websocket_connect(path) as sock:
            answer(sock, key, "main")
            assert sock.receive_json()["duplex"] == "full"
            ready = sock.receive_json()
            assert ready["mic"] and ready["conversation"] == "ready"
            link = hub._devices[DEVICE].link
            bridge = link.bridge
            for mode in ("half", "full", "half"):
                resp = api_client.post("/api/robot-settings/behavior", json={"duplex": mode})
                assert resp.status_code == 200 and resp.json()["behavior"]["duplex"] == mode
                api_client.portal.call(until, lambda: link.last_state["duplex"] == mode)
                assert sock.receive_json() == {**ready, "duplex": mode}
                assert link.bridge is bridge
            assert json.loads(device_mapper.get_by_device_id(DEVICE).conversation_param) == {**params, "duplex": "half"}
            sock.close()
            api_client.portal.call(until, lambda: not hub.is_device_online(DEVICE))
        with api_client.websocket_connect(path) as sock:
            answer(sock, key, "main")
            assert sock.receive_json()["duplex"] == "half"
            assert sock.receive_json()["duplex"] == "half"
    finally:
        api_client.portal.call(hub.shutdown)


def test_guest_interacts_until_account_requests_screen_code(api_client, monkeypatch):
    from deskbot_server.auth import device_key
    did = "brfk_0123456789ab"
    path = "/asr_chat?device_id=" + did
    key = ec.generate_private_key(ec.SECP256R1())
    DeviceWsService.reset_instance()
    monkeypatch.setattr("deskbot_server.service.moss_live_service.MossLiveClient", lambda config: FakeClient())
    monkeypatch.setattr("deskbot_server.client.flecket_live.FlecketLiveClient", lambda config: FakeClient())
    hub = DeviceWsService()
    monkeypatch.setenv("DESKBOT_FLECKET_PROVISIONING_TOKEN", "test-provision")

    def refused(route, channel, signer=key):
        with api_client.websocket_connect(route) as sock:
            answer(sock, signer, channel, did)
            with pytest.raises(WebSocketDisconnect):
                sock.receive_json()

    try:
        with monkeypatch.context() as ctx:
            ctx.setattr(device_key, "get_config", lambda: {"server": {"device_auth": "strict"}})
            refused(path, "main")
        refused("/camera_uplink?device_id=" + did, "camera")
        assert device_mapper.get_by_device_id(did) is None
        _login(api_client)
        with api_client.websocket_connect(path) as sock:
            answer(sock, key, "main", did)
            state = sock.receive_json()
            assert "claim_code" not in state and state["idle_mode"] == "full"
            if state["conversation"] == "connecting":
                state = sock.receive_json()
            assert state["conversation"] == "ready" and state["mic"]
            activated_at = device_mapper.get_by_device_id(did).activated_at
            assert activated_at is not None
            refused(path, "main", ec.generate_private_key(ec.SECP256R1()))
            refused("/camera_uplink?device_id=" + did, "camera", ec.generate_private_key(ec.SECP256R1()))
            url = "/app/api/devices/claim-code"
            response = api_client.post(url, json={"device_id":did})
            assert response.status_code == 200, response.text
            assert set(response.json()) == {"ok", "expires_in"}
            assert 0 < response.json()["expires_in"] <= 60
            for _ in range(5):
                state = sock.receive_json()
                if "claim_code" in state:
                    break
            assert state["conversation"] == "disabled" and not state["mic"] and not state["camera_ms"]
            code = state["claim_code"]
            assert 100000 <= code <= 999999 and 0 < state["claim_ms"] <= 60000
            assert api_client.post(url, json={"device_id":did}).status_code == 400
            _login(api_client, "other")
            payload = {"device_id":did, "claim_code":code}
            assert api_client.post("/app/api/devices", json=payload).status_code == 400
            _login(api_client)
            assert api_client.post("/app/api/devices", json={**payload, "claim_code":"000000"}).status_code == 400
            assert api_client.post("/app/api/devices", json=payload).status_code == 200
            resumed = sock.receive_json()
            assert "claim_code" not in resumed and resumed["idle_mode"] == "full"
            if resumed["conversation"] == "connecting":
                resumed = sock.receive_json()
            assert resumed["conversation"] == "ready" and resumed["mic"]
            assert api_client.post("/app/api/devices", json=payload).status_code == 400
            assert api_client.post(url, json={"device_id":did}).status_code == 400
            assert api_client.delete("/app/api/devices/"+did+"?transfer=1").status_code == 200
            with pytest.raises(WebSocketDisconnect):
                sock.receive_json()
        assert device_mapper.get_by_device_id(did).activated_at == activated_at
        assert api_client.delete(PATH.replace(DEVICE,did), headers=HEADERS).json()["changed"]
        refused(path, "main")
    finally:
        api_client.portal.call(hub.shutdown)


def test_signed_reset_is_idempotent_and_only_restores_provisioned_grant(api_client, monkeypatch):
    from deskbot_server.service.conversation_service import flecket_config
    from tests.test_device_ownership import _seed
    from tests.test_internal_flecket import BODY

    monkeypatch.setenv("DESKBOT_FLECKET_PROVISIONING_TOKEN", "test-provision")
    key = ec.generate_private_key(ec.SECP256R1())
    enroll(api_client, key)
    assert api_client.put(PATH.replace("/key", "/flecket"), headers=HEADERS, json=BODY).status_code == 200
    set_conversation(DEVICE, "moss-live", '{"api_key":"personal","flecket":{"cloud_api_key":"user-secret"}}')
    _seed(DEVICE)
    hub = DeviceWsService()
    path = "/asr_chat?device_id=" + DEVICE
    request = "f0"*16

    def reset():
        with api_client.websocket_connect(path) as sock:
            answer(sock, key, "main", reset=request)
            assert sock.receive_json() == {"type":"reset_done","id":request}

    try:
        with api_client.websocket_connect(path) as sock:
            answer(sock, ec.generate_private_key(ec.SECP256R1()), "main", reset=request)
            with pytest.raises(WebSocketDisconnect):
                sock.receive_json()
        assert device_mapper.get_by_device_id(DEVICE).owner_user_id == "owner"
        reset()
        device = device_mapper.get_by_device_id(DEVICE)
        assert not device.owner_user_id and "personal" not in device.conversation_param
        assert flecket_config(DEVICE).api_key == BODY["api_key"]
        device_mapper.set_auto_reply(DEVICE, False)
        with api_client.websocket_connect(path) as sock:
            answer(sock, key, "main")
            assert "claim_code" not in sock.receive_json()
            _login(api_client, "owner")
            assert api_client.post("/app/api/devices", json={"device_id":DEVICE}).status_code == 400
            _login(api_client, "other")
            assert api_client.post("/app/api/devices/claim-code", json={"device_id":DEVICE}).status_code == 200
            code = sock.receive_json()["claim_code"]
            assert api_client.post("/app/api/devices", json={"device_id":DEVICE, "claim_code":code}).status_code == 200
            assert "claim_code" not in sock.receive_json()
            device_mapper.update_volume(DEVICE, 32)
            reset()
            device = device_mapper.get_by_device_id(DEVICE)
            assert device.owner_user_id == "other" and device.volume == 32
            sock.close()
            api_client.portal.call(until, lambda: not hub.is_device_online(DEVICE))
    finally:
        api_client.portal.call(hub.shutdown)


@pytest.mark.parametrize("reason", ["timeout", "wrong", "disconnect", "legacy"])
def test_pairing_exit_without_binding(api_client, monkeypatch, reason):
    from deskbot_server.service import device_pairing
    DeviceWsService.reset_instance()
    hub = DeviceWsService()
    did = "brfk_0123456789ab"
    path = "/asr_chat?device_id=" + did
    key = ec.generate_private_key(ec.SECP256R1())
    monkeypatch.setattr("deskbot_server.client.flecket_live.FlecketLiveClient", lambda config: FakeClient())
    monkeypatch.setattr("deskbot_server.service.moss_live_service.MossLiveClient", lambda config: FakeClient())
    if reason == "timeout":
        monkeypatch.setattr(device_pairing, "TTL", 1)
    url = "/app/api/devices/claim-code"
    data = {"device_id":did}
    assert api_client.post(url, json=data).status_code == 401
    _login(api_client)
    assert api_client.post(url, json=data).status_code == 400
    try:
        with api_client.websocket_connect(path) as sock:
            answer(sock, key, "main", did, digits=None if reason == "legacy" else 6)
            assert sock.receive_json()["conversation"] == "connecting"
            assert sock.receive_json()["mic"]
            result = api_client.post(url, json=data)
            if reason == "legacy":
                assert result.status_code == 400 and "ROM" in result.text
                assert hub._devices[did].link.wire.mic
                sock.close()
                api_client.portal.call(until, lambda: not hub.is_device_online(did))
                return
            assert result.status_code == 200
            state = sock.receive_json()
            code = state["claim_code"]
            if reason == "wrong":
                for _ in range(5):
                    assert api_client.post("/app/api/devices", json=dict(data, claim_code="000000")).status_code == 400
            if reason != "disconnect":
                api_client.portal.call(until, lambda: hub._devices[did].link.wire.mic)
                resumed = sock.receive_json()
                assert "claim_code" not in resumed and resumed["idle_mode"] == "full"
                assert sock.receive_json()["mic"]
                if reason == "wrong":
                    assert api_client.post(url, json=data).status_code == 400
            else:
                sock.close()
                api_client.portal.call(until, lambda: not hub.is_device_online(did))
            assert api_client.post("/app/api/devices", json=dict(data, claim_code=code)).status_code == 400
            assert not device_mapper.get_by_device_id(did).owner_user_id
            if reason != "disconnect":
                sock.close()
                api_client.portal.call(until, lambda: not hub.is_device_online(did))
    finally:
        api_client.portal.call(hub.shutdown)
