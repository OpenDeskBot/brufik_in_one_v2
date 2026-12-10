from deskbot_server.service.conversation_service import conversation_provider, flecket_config, moss_config
from tests._auth_compat import set_user_developer
from tests.test_controller_auth import _login
from tests.test_controller_auth import api_client as api_client


def test_roles_permissions_and_live_configuration(api_client, monkeypatch):
    url = "/api/agent-roles"
    assert api_client.get(url).status_code == 401
    _login(api_client, current_device_id="device-owner")
    assert api_client.get(url).status_code == 403
    set_user_developer("owner")
    assert api_client.get(url, headers={"X-Deskbot-Device": "device-other"}).status_code == 403
    monkeypatch.setenv("FLECKET_API_KEY", "test-key")
    monkeypatch.setenv("MOSS_API_KEY", "test-key")
    models = api_client.get(url).json()["models"]
    model = next(key for key in models if key != "moss-live-1.1")
    body = {"name": "导师", "description": "问答", "prompt": "给出提示", "model": model}
    assert api_client.post(url, json={**body, "model": "missing"}).status_code == 400
    role = api_client.post(url, json=body).json()["roles"][0]
    assert not role["enabled"]
    assert api_client.post(url, json=body).status_code == 409
    item = url + "/" + role["id"]
    baseline = flecket_config("device-owner")
    assert api_client.patch(item, json={"enabled": True}).status_code == 200
    config = flecket_config("device-owner")
    assert config.prompt == body["prompt"] and model in config.url
    assert api_client.put(item, json={**body, "prompt": "简短回答"}).status_code == 200
    assert flecket_config("device-owner").prompt == "简短回答"
    second = api_client.post(url, json={**body, "name": "伙伴", "model": "moss-live-1.0"}).json()["roles"][-1]
    second_url = url + "/" + second["id"]
    roles = api_client.patch(second_url, json={"enabled": True}).json()["roles"]
    assert [r["enabled"] for r in roles] == [False, True]
    assert conversation_provider("device-owner") == "moss-live"
    assert moss_config("device-owner").prompt == body["prompt"]
    status = api_client.get("/api/robot-settings").json()["conversation"]
    assert status["provider"] == "moss-live" and status["prompt"] == body["prompt"]
    assert status["default_provider"] == "flecket"
    assert api_client.delete(second_url).status_code == 200
    assert conversation_provider("device-owner") == "flecket"
    assert flecket_config("device-owner") == baseline
    assert api_client.patch(item, json={"enabled": True}).status_code == 200
    assert api_client.patch(item, json={"enabled": False}).status_code == 200
    assert flecket_config("device-owner") == baseline
    assert api_client.delete(second_url).status_code == 404
