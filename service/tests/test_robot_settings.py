"""设备设置接口与人脸识别开关。"""

from pathlib import Path

import pytest
import yaml

from deskbot_server.service.robot_capability import RobotCapabilityService


def test_is_local_llm_url():
    from deskbot_server.client.llm.runtime import is_local_llm_url

    assert is_local_llm_url("http://127.0.0.1:9104/v1")
    assert is_local_llm_url("http://localhost:9104")
    assert is_local_llm_url("http://10.0.0.5/v1")
    assert is_local_llm_url("http://192.168.1.10/chat")
    assert not is_local_llm_url("https://ark.cn-beijing.volces.com/api/v3")
    assert not is_local_llm_url("")
    assert not is_local_llm_url(None)


def test_validate_api_key_exempts_local_url():
    from deskbot_server.client.llm.runtime import ResolvedLlmConfig, _validate_api_key

    _validate_api_key(
        ResolvedLlmConfig(
            model="m",
            api_key="",
            api_base="http://127.0.0.1:9104/v1",
            protocol="openai",
            source="system",
            display_name="x",
        )
    )  # 本地：空 key 不抛

    with pytest.raises(ValueError, match="API Key"):
        _validate_api_key(
            ResolvedLlmConfig(
                model="m",
                api_key="",
                api_base="https://ark.cn-beijing.volces.com/api/v3",
                protocol="ark",
                source="system",
                display_name="x",
            )
        )


def test_local_llm_forces_non_stream(monkeypatch):
    from deskbot_server.client.llm import runtime as llm_runtime

    captured = {"stream": 0, "plain": 0}

    def fake_stream(*args, **kwargs):
        captured["stream"] += 1
        return '{"ok":true}', None

    def fake_plain(*args, **kwargs):
        captured["plain"] += 1
        return '{"ok":true}', None

    monkeypatch.setattr(llm_runtime, "_request_chat_completion_stream", fake_stream)
    monkeypatch.setattr(llm_runtime, "_request_chat_completion", fake_plain)

    cfg = llm_runtime.ResolvedLlmConfig(
        model="test-model",
        api_key="",
        api_base="http://127.0.0.1:9105/v1",
        protocol="openai",
        source="system",
        display_name="test",
    )

    import asyncio

    asyncio.run(llm_runtime.chat_acompletion([{"role": "user", "content": "hi"}], config=cfg, stream=True))

    assert captured["stream"] == 0  # 本地强制非流式
    assert captured["plain"] == 1


@pytest.fixture()
def temp_db(monkeypatch):
    import tempfile

    from deskbot_server.db import init_database
    from deskbot_server.db.engine import init_engine, reset_engine

    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "test.db"
        monkeypatch.setenv("DESKBOT_DB_PATH", str(db_path))
        reset_engine()
        init_engine(db_path)
        init_database()
        yield db_path


def test_api_robot_settings_endpoints(temp_db):
    from tests._auth_compat import create_user
    from deskbot_server.web.app import create_app

    create_user("robot-settings@example.com", "password1234")
    app = create_app()
    client = app.test_client()

    # 未登录 → 401
    assert client.get("/api/robot-settings").status_code == 401

    client.post("/login", data={"email": "robot-settings@example.com", "password": "password1234"})

    resp = client.get("/api/robot-settings")
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload["ok"] is True
    assert set(payload["capabilities"]) == {"face", "voiceprint"}
    assert payload["conversation"]["provider"] == "flecket"
    assert set(payload["conversation"]["profiles"]) == {"flecket", "moss-live"}

    # 行为开关（未选设备）：GET 回落默认值，写操作 → 400
    assert payload["behavior"] == {"idle_mode": "full", "auto_reply": True, "follow_mode": ""}
    assert client.post("/api/robot-settings/behavior", json={"auto_reply": False}).status_code == 400
    assert client.post("/api/robot-settings/decision", json={"provider": "unee"}).status_code == 404

    # 旧本地模型配置接口已移除
    bad = client.post("/api/robot-settings/asr", json={"provider": "bogus"})
    assert bad.status_code == 404

    # 旧清除覆盖接口已移除
    clear = client.post("/api/robot-settings/llm/clear-device-override")
    assert clear.status_code == 404


def test_robot_settings_page_renders(temp_db):
    from tests._auth_compat import create_user
    from deskbot_server.web.app import create_app

    create_user("robot-settings-page@example.com", "password1234")
    app = create_app()
    client = app.test_client()

    assert client.get("/robot-settings").status_code == 302  # 匿名跳登录

    client.post("/login", data={"email": "robot-settings-page@example.com", "password": "password1234"})
    resp = client.get("/robot-settings")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "机器人设置" in html
    assert 'value="flecket"' in html
    assert 'value="moss-live"' in html
    assert 'id="realtime-prompt"' not in html
    assert 'id="speaker-volume"' in html
    media = client.get("/my/media").get_data(as_text=True)
    assert "应用音量" not in media and "读取设备音量" not in media
    assert "停止播放" in media
    assert "/api/robot-settings/conversation" in html
    assert 'value="local"' not in html
    assert 'id="selected-asr"' not in html
    assert 'id="llm-model"' not in html
    assert 'id="tts-voice"' not in html


def test_robot_speaker_status_tracks_selected_device(temp_db, monkeypatch):
    from deskbot_server.dao.device_mapper import update_volume
    from deskbot_server.service.device_ws_service import DeviceWsService
    from deskbot_server.service.user_service import UserService
    from deskbot_server.web.app import create_app
    from tests.device_bind_helpers import bind_device_online

    user = UserService().register("speaker@example.com", "password1234")
    did = "deskbot_speaker"
    bind_device_online(user.id, did)
    update_volume(did, 0)
    client = create_app().test_client()
    client.post("/login", data={"email": "speaker@example.com", "password": "password1234"})
    path = "/api/robot-settings/speaker"
    assert client.get(path, headers={"X-Deskbot-Device": "__none__"}).get_json()["volume"] is None
    assert client.get(path, headers={"X-Deskbot-Device": "another-device"}).status_code == 403
    headers = {"X-Deskbot-Device": did}
    assert client.get(path, headers=headers).get_json() == {"online": False, "ready": False, "volume": 0}
    entry = DeviceWsService.instance()._devices[did]
    monkeypatch.setattr(entry, "ws", object())
    assert client.get(path, headers=headers).get_json() == {"online": True, "ready": False, "volume": 0}
    monkeypatch.setattr(entry, "link", object())
    assert client.get(path, headers=headers).get_json() == {"online": True, "ready": True, "volume": 0}


def test_robot_settings_behavior_writes_device(temp_db):
    """控制面板 behavior API：写 devices.auto_reply / servo_mode，关自动回复连带清跟随。"""
    from tests.device_bind_helpers import bind_device_online
    from deskbot_server.dao.device_mapper import get_auto_reply, get_camera_servo_auto_mode
    from deskbot_server.service.user_service import UserService
    from deskbot_server.web.app import create_app

    user = UserService().register("behavior-device@example.com", "password1234")
    bind_device_online(user.id, "deskbot_behavior")
    app = create_app()
    client = app.test_client()

    client.post("/login", data={"email": "behavior-device@example.com", "password": "password1234"})
    select = client.post("/app/api/devices/select", json={"device_id": "deskbot_behavior"})
    assert select.status_code == 200

    # 已选设备：非法 follow_mode → 400（参数校验分支）
    bad = client.post("/api/robot-settings/behavior", json={"auto_reply": True, "follow_mode": "bogus"})
    assert bad.status_code == 400
    assert bad.get_json()["ok"] is False

    # 只开跟随三档之一 → 落库 servo_mode
    ok = client.post("/api/robot-settings/behavior", json={"follow_mode": "gaze"})
    assert ok.status_code == 200
    assert ok.get_json()["behavior"] == {"idle_mode": "full", "auto_reply": True, "follow_mode": "gaze"}
    assert get_camera_servo_auto_mode("deskbot_behavior") == "gaze"

    path = "/api/robot-settings/behavior"
    for invalid in ("bad", False, None, 1, [], {}):
        assert client.post(path, json={"auto_reply": False, "idle_mode": invalid}).status_code == 400
    for mode in ("off", "face", "full"):
        state = {"idle_mode": mode, "auto_reply": True, "follow_mode": "gaze"}
        assert client.post(path, json={"idle_mode": mode}).get_json()["behavior"] == state
        assert client.get("/api/robot-settings").get_json()["behavior"] == state

    # 关自动回复 → 连带清空跟随（与设备调试页一致）
    ok = client.post("/api/robot-settings/behavior", json={"auto_reply": False})
    assert ok.status_code == 200
    assert ok.get_json()["behavior"] == {"idle_mode": "full", "auto_reply": False, "follow_mode": ""}
    assert get_auto_reply("deskbot_behavior") is False
    assert get_camera_servo_auto_mode("deskbot_behavior") == ""

    # 再开自动回复 → 开跟随；点亮的模式再点一次（空串）→ 关闭；GET 回读一致
    ok = client.post("/api/robot-settings/behavior", json={"auto_reply": True, "follow_mode": "follow"})
    assert ok.get_json()["behavior"] == {"idle_mode": "full", "auto_reply": True, "follow_mode": "follow"}
    ok = client.post("/api/robot-settings/behavior", json={"follow_mode": ""})
    assert ok.get_json()["behavior"] == {"idle_mode": "full", "auto_reply": True, "follow_mode": ""}
    snap = client.get("/api/robot-settings").get_json()
    assert snap["behavior"] == {"idle_mode": "full", "auto_reply": True, "follow_mode": ""}


def _face_svc(tmp_path, monkeypatch):
    """隔离单例：fake configure（真实 configure 已在主服务运行验证），只验证 config 落盘与状态。"""
    p = tmp_path / "config.yaml"
    p.write_text(yaml.safe_dump({}, allow_unicode=True, sort_keys=False), encoding="utf-8")
    monkeypatch.setattr(
        "deskbot_server.service.robot_capability.CameraFaceService.configure", lambda self, runtime: None
    )
    return RobotCapabilityService(config_path=p)


def test_face_status_default_insightface(tmp_path, monkeypatch):
    svc = _face_svc(tmp_path, monkeypatch)
    status = svc.get_external_status()
    face = status["capabilities"]["face"]
    assert face["current"] == "insightface"
    assert [c["id"] for c in face["candidates"]] == ["none", "insightface"]


def test_apply_face_none_writes_mode(tmp_path, monkeypatch):
    svc = _face_svc(tmp_path, monkeypatch)
    status = svc.apply_face("none")
    cfg = yaml.safe_load((tmp_path / "config.yaml").read_text(encoding="utf-8"))
    assert cfg["camera_face"]["mode"] == "none"
    assert status["capabilities"]["face"]["current"] == "none"


def test_apply_face_insightface_switches_back(tmp_path, monkeypatch):
    svc = _face_svc(tmp_path, monkeypatch)
    svc.apply_face("none")
    status = svc.apply_face("insightface")
    cfg = yaml.safe_load((tmp_path / "config.yaml").read_text(encoding="utf-8"))
    assert cfg["camera_face"]["mode"] == "insightface"
    assert status["capabilities"]["face"]["current"] == "insightface"


def test_apply_face_idempotent_same_mode(tmp_path, monkeypatch):
    svc = _face_svc(tmp_path, monkeypatch)
    status = svc.apply_face("insightface")
    assert status["capabilities"]["face"]["current"] == "insightface"


def test_apply_face_unknown_mode_rejected(tmp_path, monkeypatch):
    from deskbot_server.service.robot_capability import CapabilityError

    svc = _face_svc(tmp_path, monkeypatch)
    try:
        svc.apply_face("bogus")
    except CapabilityError as exc:
        assert "未知的 FACE 能力" in str(exc)
    else:
        raise AssertionError("expected CapabilityError")

def test_idle_mode_migration_preserves_off_and_runs_once():
    from sqlalchemy import create_engine, inspect

    from deskbot_server.db.init_db import _migrate_devices_schema

    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE devices (device_id TEXT PRIMARY KEY, live_mode BOOLEAN NOT NULL)")
        conn.exec_driver_sql("INSERT INTO devices VALUES ('a',0),('b',1)")
    _migrate_devices_schema(engine)
    with engine.begin() as conn:
        assert "live_mode" not in {col["name"] for col in inspect(conn).get_columns("devices")}
        assert conn.exec_driver_sql("SELECT idle_mode FROM devices ORDER BY device_id").scalars().all() == ["off", "full"]
        conn.exec_driver_sql("UPDATE devices SET idle_mode='face' WHERE device_id='a'")
    _migrate_devices_schema(engine)
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT idle_mode FROM devices WHERE device_id='a'").scalar() == "face"
