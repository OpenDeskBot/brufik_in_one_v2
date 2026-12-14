import json
from unittest.mock import AsyncMock

from deskbot_server.dao import device_mapper
from deskbot_server.dao.conversation_mapper import get_conversation, set_conversation
from deskbot_server.service import conversation_service as service
from deskbot_server.service.device_ws_service import DeviceWsService
from deskbot_server.service.user_service import UserService
from tests.test_controller_auth import _login
from tests.test_controller_auth import api_client as api_client

PATH = "/api/internal/devices/device-other/flecket"
ENV = "DESKBOT_FLECKET_PROVISIONING_TOKEN"
AUTH = {"Authorization": "Bearer provisioning-test-token"}
BODY = {"model": "agent+A", "api_key": "device-secret", "voice": "voice/B"}
NEW_DEVICE = "brfk_aabbccddeeff"


def test_provisioning_requires_its_own_token_and_is_undocumented(api_client, monkeypatch):
    assert "/api/internal/" not in api_client.get("/openapi.json").text
    _login(api_client, "other")
    before = get_conversation("device-other")
    monkeypatch.delenv(ENV, raising=False)
    assert api_client.put(PATH, headers=AUTH, json=BODY).status_code == 401
    monkeypatch.setenv(ENV, "provisioning-test-token")
    for headers in ({}, {"Authorization": "Bearer device-secret"}):
        assert api_client.put(PATH, headers=headers, json=BODY).status_code == 401
    assert get_conversation("device-other") == before


def test_offline_provisioning_survives_first_connection_and_claim(api_client, monkeypatch):
    monkeypatch.setenv(ENV, "provisioning-test-token")
    path = PATH.replace("device-other", NEW_DEVICE)
    hub = DeviceWsService()
    try:
        assert api_client.put(path, json=BODY).status_code == 401
        assert get_conversation(NEW_DEVICE) is None
        response = api_client.put(path, headers=AUTH, json=BODY)
        assert response.status_code == 200 and BODY["api_key"] not in response.text
        device = device_mapper.get_by_device_id(NEW_DEVICE)
        assert device.owner_user_id is None and device.conversation_provider == "flecket"
        assert not hub.is_device_online(NEW_DEVICE)
        assert api_client.put(path, headers=AUTH, json=BODY).status_code == 200

        api_client.portal.call(hub.register, NEW_DEVICE, AsyncMock())
        import pytest
        from tests.device_bind_helpers import pairing_for
        with pytest.raises(ValueError, match="验证码"):
            UserService().bind_device("owner", NEW_DEVICE)
        with pairing_for("owner", NEW_DEVICE) as code:
            claimed = UserService().bind_device("owner", NEW_DEVICE, claim_code=code)
        assert claimed.id == device.id and claimed.owner_user_id == "owner"
        config = service.flecket_config(NEW_DEVICE)
        assert config.device_id == NEW_DEVICE and config.api_key == BODY["api_key"]
        assert config.voice == BODY["voice"] and config.url.endswith("?model=agent%2BA")
    finally:
        api_client.portal.call(hub.shutdown)


def test_provisioning_updates_only_selected_device_and_reconnects_once(api_client, monkeypatch):
    monkeypatch.setenv(ENV, "provisioning-test-token")
    reconnect = AsyncMock()
    monkeypatch.setattr(service, "reconnect_conversation", reconnect)
    owner_before = get_conversation("device-owner")
    set_conversation("device-other", "flecket", json.dumps({
        "api_key": "moss-secret", "agent": {"persona": "小歪"},
        "flecket": {"camera": True, "api_key": "old-endpoint-key"},
    }))
    for _ in range(2):
        response = api_client.put(PATH, headers=AUTH, json=BODY)
        assert response.status_code == 200, response.text
        assert response.json() == {"ok": True, "device_id": "device-other", "model": "agent+A", "voice": "voice/B"}
    config = service.flecket_config("device-other")
    assert config.url == "wss://flecket.cn/v1/realtime?model=agent%2BA"
    assert (config.api_key, config.voice, config.camera, config.agent.persona) == ("device-secret", "voice/B", True, "小歪")
    assert service.moss_config("device-other").api_key == "moss-secret"
    assert get_conversation("device-owner") == owner_before
    reconnect.assert_awaited_once_with("device-other")

    set_conversation("device-other", "moss-live", get_conversation("device-other")["conversation_param"])
    assert api_client.put(PATH, headers=AUTH, json={**BODY, "api_key": "rotated", "voice": ""}).status_code == 200
    assert service.conversation_provider("device-other") == "moss-live"
    assert service.flecket_config("device-other").api_key == "rotated"
    assert service.flecket_config("device-other").voice == ""
    reconnect.assert_awaited_once()


def test_invalid_provisioning_and_conflicts_do_not_overwrite_settings(api_client, monkeypatch):
    monkeypatch.setenv(ENV, "provisioning-test-token")
    before = get_conversation("device-other")
    for changes in ({"model": "a b"}, {"voice": None}, {"api_key": "****"}, {"api_key": ""}, {"url": "https://other.example"}):
        response = api_client.put(PATH, headers=AUTH, json={**BODY, **changes})
        assert response.status_code == 422 and "device-secret" not in response.text
    assert api_client.put(PATH, headers=AUTH, json={"model": "a"}).status_code == 422
    new_path = PATH.replace("device-other", NEW_DEVICE)
    assert api_client.put(new_path, headers=AUTH, json={**BODY, "api_key": ""}).status_code == 422
    assert get_conversation(NEW_DEVICE) is None
    assert api_client.put(PATH.replace("device-other", "global"), headers=AUTH, json=BODY).status_code == 422
    monkeypatch.setattr(service, "update_conversation", lambda *args, **kwargs: 0)
    assert api_client.put(new_path, headers=AUTH, json=BODY).status_code == 409
    assert get_conversation(NEW_DEVICE) is None
    assert api_client.put(PATH, headers=AUTH, json=BODY).status_code == 409
    assert get_conversation("device-other") == before
