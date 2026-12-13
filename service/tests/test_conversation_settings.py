from __future__ import annotations

import asyncio
import json

import pytest
from sqlalchemy import create_engine, text

from deskbot_server.dao import device_mapper, user_mapper
from deskbot_server.dao.conversation_mapper import get_conversation, set_conversation
from deskbot_server.model.realtime import DEFAULT_VOICE
from deskbot_server.service.conversation_service import conversation_provider, conversation_status, save_conversation
from tests.test_controller_auth import _login
from tests.test_controller_auth import api_client as api_client


@pytest.fixture
def device(monkeypatch):
    monkeypatch.delenv("MOSS_API_KEY", raising=False)
    monkeypatch.delenv("FLECKET_API_KEY", raising=False)
    user_mapper.create("u", "conversation@example.com", "unused", False)
    device_mapper.insert("pk", "robot", "u", "robot")
    device_mapper.update_llm_provider("robot", "realtime")
    device_mapper.update_tts_provider("robot", "macos")
    return "robot"


def test_default_switch_and_preserve_local_settings(device):
    async def run():
        assert conversation_provider(device) == "flecket"
        with pytest.raises(ValueError):
            await save_conversation(device, {"provider": "moss-live"})
        status = await save_conversation(
            device,
            {
                "provider": "moss-live",
                "api_key": "not-returned",
                "voice": DEFAULT_VOICE,
                "camera": True,
                "prompt": "简洁回答",
            },
        )
        assert status["configured"] and status["camera"] and status["provider"] == "moss-live"
        assert "not-returned" not in json.dumps(status)
        assert "prompt" not in status
        assert "prompt" not in json.loads(get_conversation(device)["conversation_param"])
        with pytest.raises(ValueError, match="本地模型组合已移除"):
            await save_conversation(device, {"provider": "local", "api_key": ""})
        assert conversation_provider(device) == "moss-live"
        before = device_mapper.get_by_device_id(device)
        assert before.llm_provider == "realtime" and before.tts_provider == "macos"
        assert json.loads(get_conversation(device)["conversation_param"])["api_key"] == "not-returned"
        await save_conversation(device, {"provider": "moss-live", "api_key": "********"})
        assert conversation_status(device)["configured"]

    asyncio.run(run())


@pytest.mark.parametrize(
    "body",
    [
        {},
        [],
        {"provider": []},
        {"provider": "other"},
        {"provider": "moss-live", "camera": "yes"},
        {"provider": "local", "voice": "unknown"},
        {"provider": "local", "prompt": ""},
    ],
)
def test_invalid_settings_leave_state_unchanged(device, body):
    async def run():
        with pytest.raises(ValueError):
            await save_conversation(device, body)
        assert conversation_provider(device) == "flecket"

    asyncio.run(run())


def test_environment_key_is_server_only(device, monkeypatch):
    monkeypatch.setenv("MOSS_API_KEY", "env-secret")
    asyncio.run(save_conversation(device, {"provider": "moss-live"}))
    assert conversation_status(device)["configured"]
    assert "env-secret" not in str(conversation_status(device))
    assert "env-secret" not in get_conversation(device)["conversation_param"]


def test_startup_rejects_missing_columns_without_upgrading(tmp_path, monkeypatch):
    from deskbot_server.db import init_db

    engine = create_engine("sqlite:///" + str(tmp_path / "old.db"))
    with engine.begin() as c:
        c.execute(text("CREATE TABLE devices (device_id TEXT, llm_provider TEXT, tts_provider TEXT)"))
        c.execute(text("INSERT INTO devices VALUES ('old','realtime','macos')"))
    monkeypatch.setattr(init_db, "init_engine", lambda: engine)
    with pytest.raises(RuntimeError, match="devices"):
        init_db.init_database()
    with engine.connect() as c:
        assert tuple(c.execute(text("SELECT * FROM devices")).one()) == ("old", "realtime", "macos")
        assert c.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'").all() == [("devices",)]
    engine.dispose()


def test_api_requires_owner_and_never_returns_key(api_client, monkeypatch):
    monkeypatch.delenv("MOSS_API_KEY", raising=False)
    url = "/api/robot-settings/conversation"
    assert api_client.post(url, json={"provider": "local"}).status_code == 401
    _login(api_client, current_device_id="device-other")
    assert api_client.post(url, json={"provider": "local"}).status_code == 400
    assert conversation_provider("device-other") == "flecket"
    assert api_client.post(url + "?device_id=device-other", json={"provider": "local"}).status_code == 400
    api_client.cookies.clear()
    _login(api_client, current_device_id="device-owner")
    response = api_client.post(url, json={"provider": "moss-live", "api_key": "private-test-key"})
    assert response.status_code == 200, response.text
    assert "private-test-key" not in response.text
    assert response.json()["conversation"]["configured"]
    assert api_client.post(url, json={"provider": "local"}).status_code == 400


def test_flecket_settings_are_independent_and_secret(device, monkeypatch):
    from deskbot_server.model.realtime import FLECKET_URL
    from deskbot_server.service.conversation_service import flecket_config, moss_config

    monkeypatch.delenv("FLECKET_API_KEY", raising=False)

    async def run():
        await save_conversation(device, {"provider": "moss-live", "api_key": "moss-secret", "voice": DEFAULT_VOICE})
        with pytest.raises(ValueError):
            await save_conversation(device, {"provider": "flecket"})
        result = await save_conversation(device, {"provider": "flecket", "api_key": "flecket-secret",
            "url": "http://127.0.0.1:9110/", "voice": "Tingting", "prompt": "简洁回答", "camera": True})
        assert "prompt" not in json.loads(get_conversation(device)["conversation_param"])["flecket"]
        assert result["provider"] == conversation_provider(device) == "flecket"
        assert result["url"] == FLECKET_URL and result["camera"]
        assert "flecket-secret" not in json.dumps(result) and "moss-secret" not in json.dumps(result)
        assert flecket_config(device).api_key == "flecket-secret"
        assert moss_config(device).api_key == "moss-secret"
        await save_conversation(device, {"provider": "moss-live", "api_key": ""})
        assert moss_config(device).voice == DEFAULT_VOICE
        await save_conversation(device, {"provider": "flecket", "api_key": "********"})
        assert flecket_config(device).voice == "Tingting"
        assert flecket_config(device).api_key == "flecket-secret"
        await save_conversation(device, {"provider": "moss-live", "voice": DEFAULT_VOICE, "camera": False})
        assert flecket_config(device).camera is True
        assert moss_config(device).api_key == "moss-secret"
        await save_conversation(device, {"provider": "flecket"})
        before = get_conversation(device)
        with pytest.raises(ValueError):
            await save_conversation(device, {"provider": "flecket", "url": "ws://key:secret@host"})
        assert get_conversation(device) == before

    asyncio.run(run())


def test_flecket_environment_key_and_owner_api(api_client, monkeypatch):
    monkeypatch.setenv("FLECKET_API_KEY", "env-flecket-key")
    _login(api_client, current_device_id="device-owner")
    response = api_client.post("/api/robot-settings/conversation", json={"provider": "flecket"})
    assert response.status_code == 200, response.text
    assert response.json()["conversation"]["provider"] == "flecket"
    assert response.json()["conversation"]["configured"]
    assert "env-flecket-key" not in response.text
    assert "env-flecket-key" not in get_conversation("device-owner")["conversation_param"]
    api_client.cookies.clear()
    _login(api_client, current_device_id="device-other")
    response = api_client.post("/api/robot-settings/conversation", json={"provider": "flecket"})
    assert response.status_code == 400
    assert conversation_provider("device-other") == "flecket"


def test_flecket_barge_in_is_explicitly_configurable(device, monkeypatch):
    from deskbot_server.service.conversation_service import flecket_config
    monkeypatch.setenv("FLECKET_API_KEY", "test-key")

    async def run():
        status = await save_conversation(device, {"provider": "flecket"})
        assert status["allow_barge_in"] is True and status["camera"] is True
        await save_conversation(device, {"provider": "flecket", "allow_barge_in": False, "camera": False})
        assert not flecket_config(device).allow_barge_in and not flecket_config(device).camera
        await save_conversation(device, {"provider": "flecket", "allow_barge_in": True})
        assert flecket_config(device).allow_barge_in is True
        with pytest.raises(ValueError):
            await save_conversation(device, {"provider": "flecket", "allow_barge_in": "true"})

    asyncio.run(run())


def test_saved_agent_defaults_and_custom_endpoint_roundtrip(device, monkeypatch):
    from deskbot_server.service import conversation_service as service

    endpoint = "wss://voice.example/v1/realtime?model=agent_saved"
    monkeypatch.setattr(service, "get_config", lambda: {"conversation": {"flecket": {
        "url": endpoint, "agents": [{"name": "Saved agent", "model": "agent_saved"}],
    }}})
    monkeypatch.setenv("FLECKET_API_KEY", "server-secret")

    async def run():
        status = await save_conversation(device, {"provider": "flecket", "prompt": "", "voice": ""})
        assert status["url"] == endpoint
        assert status["agents"] == [{"name": "Saved agent", "model": "agent_saved"}]
        assert "prompt" not in status and "prompt" not in status["profiles"]["flecket"]
        assert "server-secret" not in json.dumps(status)
        custom = "https://other.example/v1?model=agent_other"
        status = await save_conversation(device, {"provider": "flecket", "url": custom})
        assert status["url"] == "wss://other.example/v1/realtime?model=agent_other"
        assert service.flecket_config(device).url == status["url"]

    asyncio.run(run())


def test_cloud_agent_environment_override_is_normalized(monkeypatch):
    from deskbot_server.config import merge_environment

    monkeypatch.setenv("FLECKET_URL", "https://cloud.example/v1?model=agent_cloud")
    config = merge_environment({"conversation": {"flecket": {"agents": [
        {"name": "Saved", "model": "agent_saved"},
    ]}}})
    assert config["conversation"]["flecket"]["url"] == "wss://cloud.example/v1/realtime?model=agent_cloud"
    assert config["conversation"]["flecket"]["agents"][0]["model"] == "agent_saved"


def test_agent_catalog_cannot_expose_credentials():
    from deskbot_server.config import validate_config

    with pytest.raises(ValueError):
        validate_config({"conversation": {"flecket": {"agents": [
            {"name": "Saved", "model": "agent_saved", "api_key": "private"},
        ]}}})


def test_public_catalog_and_device_key_replacement(api_client, monkeypatch):
    import httpx
    from deskbot_server.client import flecket_catalog
    from deskbot_server.service.conversation_service import flecket_config

    calls = []
    model = {"id": "model+A", "name": "问答", "description": "实时语音",
             "voices": [{"id": "voice/B", "label": "自然"}], "default_voice": "voice/B"}

    def upstream(request):
        calls.append(request.url.path)
        assert request.url.host == "flecket.cn" and request.url.scheme == "https"
        assert request.url.path == "/v1/models"
        assert not request.url.query and "authorization" not in request.headers
        return httpx.Response(200, json={"data": [model]})

    client = httpx.AsyncClient
    monkeypatch.setattr(flecket_catalog.httpx, "AsyncClient",
                        lambda **kwargs: client(transport=httpx.MockTransport(upstream), **kwargs))
    base = "/api/robot-settings/"
    _login(api_client, current_device_id="device-owner")
    assert api_client.get(base+"flecket-models", headers={"X-Deskbot-Device": "__none__"}).json()["models"] == [model]
    api_client.post(base+"conversation", json={"provider": "moss-live", "api_key": "moss-key"})
    for key in ("first-key", "replacement-key"):
        result = api_client.put(base+"provider-key", json={"provider": "flecket", "api_key": key})
        assert result.status_code == 200 and key not in result.text
        assert result.json()["conversation"]["default_provider"] == "moss-live"
    result = api_client.post(base+"conversation", json={"provider": "flecket", "model": "model+A", "voice": "voice/B"})
    assert result.status_code == 200 and "replacement-key" not in result.text
    config = flecket_config("device-owner")
    assert config.url == "wss://flecket.cn/v1/realtime?model=model%2BA"
    assert (config.device_id, config.voice, config.api_key) == ("device-owner", "voice/B", "replacement-key")
    assert calls == ["/v1/models"]



def test_agent_preferences_are_device_scoped_and_independent_of_model_key(api_client):
    from deskbot_server.service.conversation_service import flecket_config, moss_config

    url = "/api/robot-settings/agent"
    assert api_client.patch(url, json={"miot": True}).status_code == 401
    _login(api_client, current_device_id="device-owner")
    original = conversation_status("device-owner")["agent"]
    assert original["persona"] and original["memory"] and not original["miot"]
    assert "include_time" not in original
    row = get_conversation("device-owner")
    params = json.loads(row["conversation_param"] or "{}")
    params["agent"] = {"include_time": False}
    set_conversation("device-owner", row["conversation_provider"], json.dumps(params))
    assert conversation_status("device-owner")["agent"] == original
    changes = {"persona": "你是阿蓝。"}
    assert api_client.patch(url, json={**changes, "include_time": False}).json()["agent"] == {**original, **changes}
    assert "include_time" not in json.loads(get_conversation("device-owner")["conversation_param"])["agent"]
    added = {"reminders", "face", "voiceprint", "performance", "volume", "media"}
    assert all(original[name] is True for name in added)
    tools = {"memory": False, "miot": True, **dict.fromkeys(added, False)}
    result = api_client.patch(url, json=tools)
    assert result.json()["agent"] == {**original, **changes, **tools}
    assert api_client.patch(url, json={"miot": "true", "persona": "错误更新"}).status_code == 400
    assert api_client.patch(url, json={"persona": ""}).status_code == 400
    assert api_client.patch(url, json={"miot": True}, headers={"X-Deskbot-Device": "device-other"}).status_code == 403
    assert conversation_status("device-other")["agent"] == original
    assert api_client.post("/api/robot-settings/conversation", json={"provider": "moss-live", "api_key": "test-key"}).status_code == 200
    prefs = moss_config("device-owner").agent
    assert prefs == flecket_config("device-owner").agent
    assert prefs.persona == changes["persona"] and prefs.miot and not prefs.memory


def test_persona_and_greeting_defaults_reach_both_agents_and_settings(api_client):
    from deskbot_server.model.realtime import DEFAULT_FACE_GREETING_PROMPT, DEFAULT_PERSONA, LEGACY_FACE_GREETING_PROMPT
    from deskbot_server.service.conversation_service import LEGACY_PERSONA, flecket_config, moss_config

    device = "device-owner"
    _login(api_client, current_device_id=device)
    row = get_conversation(device)
    params = json.loads(row["conversation_param"] or "{}")
    for previous in (None, " ", LEGACY_FACE_GREETING_PROMPT):
        params["agent"] = {"persona": LEGACY_PERSONA, "face_greeting_prompt": previous, "face_greeting": False}
        set_conversation(device, row["conversation_provider"], json.dumps(params))
        agent = api_client.get("/api/robot-settings").json()["conversation"]["agent"]
        assert agent["persona"] == DEFAULT_PERSONA
        assert agent["face_greeting_prompt"] == DEFAULT_FACE_GREETING_PROMPT
        assert agent["face_greeting"] is False
        assert moss_config(device).agent == flecket_config(device).agent
        assert moss_config(device).agent.face_greeting_prompt == agent["face_greeting_prompt"]

    url = "/api/robot-settings/agent"
    custom = {"persona": "你是星星。", "face_greeting_prompt": "看到我时说一声嗨。"}
    result = api_client.patch(url, json=custom).json()["agent"]
    assert all(result[k] == v for k, v in custom.items())
    assert flecket_config(device).agent.face_greeting_prompt == custom["face_greeting_prompt"]
    restored = api_client.patch(url, json={"face_greeting_prompt": " "}).json()["agent"]
    assert restored["face_greeting_prompt"] == DEFAULT_FACE_GREETING_PROMPT
    assert restored["persona"] == custom["persona"] and restored["face_greeting"] is False
