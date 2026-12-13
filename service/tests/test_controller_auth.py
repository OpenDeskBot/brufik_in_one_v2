"""HTTP 控制器认证与设备隔离回归：使用真实会话签名、数据库和应用中间件。"""

from __future__ import annotations

import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner
from sqlalchemy import text

from deskbot_server.auth.debug_ws_token import issue_debug_ws_token
from deskbot_server.controller import runtime, web_controller
from deskbot_server.controller.app import create_fastapi_app
from deskbot_server.dao import device_mapper, user_mapper
from deskbot_server.db import init_database
from deskbot_server.db.engine import get_session, reset_engine
from deskbot_server.service import device_data_paths as device_data

SECRET = "controller-auth-test-secret"
SETTINGS = [
    ("/api/asr_auto_reply", {"enabled": "0"}, "auto_reply", False),
    ("/api/camera_servo_auto_mode", {"mode": "gaze"}, "servo_mode", "gaze"),
    ("/api/debug_prefs", {"asr_auto_reply": "0"}, "auto_reply", False),
]


@pytest.fixture()
def api_client(tmp_path, monkeypatch):
    monkeypatch.setenv("DESKBOT_DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("DESKBOT_WEB_SECRET_KEY", SECRET)
    monkeypatch.setattr(device_data, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(web_controller, "SERVO_CFG_FILE", str(tmp_path / "servo.json"))
    reset_engine()
    init_database()
    for uid in ("owner", "other"):
        user_mapper.create(uid, f"{uid}@example.com", "unused-password-hash", False)
        device_mapper.insert(f"pk-{uid}", f"device-{uid}", uid, uid)

    rt = SimpleNamespace(
        ws_path="/asr_chat",
        scheduler=None,
        chat=SimpleNamespace(),
        device_ws=SimpleNamespace(
            shutdown=AsyncMock(),
            snapshot=Mock(return_value=[{"device_id": "device-owner"}, {"device_id": "device-other"}]),
        ),
        bus_service=SimpleNamespace(
            max_events=100,
            snapshot=Mock(
                return_value=[{"device_id": "device-other", "seq": 1}, {"device_id": "device-owner", "seq": 2}]
            ),
        ),
    )
    monkeypatch.setattr(runtime, "_RUNTIME", rt)
    try:
        with TestClient(create_fastapi_app(rt)) as client:
            yield client
    finally:
        reset_engine()


def _login(client, user_id="owner", **session):
    payload = base64.b64encode(json.dumps({"user_id": user_id, **session}).encode())
    client.cookies.set("deskbot_session", TimestampSigner(SECRET).sign(payload).decode())


@pytest.mark.parametrize("path", ["/api/devices", *(row[0] for row in SETTINGS), "/api/servo_config"])
def test_anonymous_http_api_is_rejected_before_business(api_client, path):
    response = api_client.get(path, params={"device_id": "device-owner", "enabled": "0"})
    assert response.status_code == 401
    assert response.json() == {"ok": False, "error": "unauthorized"}
    runtime.get_runtime().device_ws.snapshot.assert_not_called()
    assert device_mapper.get_auto_reply("device-owner") is True


@pytest.mark.parametrize("credential", ["cookie", "token"])
@pytest.mark.parametrize("user_state", ["missing", "disabled"])
def test_stale_identity_is_rejected(api_client, credential, user_state):
    uid = "deleted-user" if user_state == "missing" else "owner"
    if user_state == "disabled":
        session = get_session()
        session.execute(text("UPDATE users SET is_active = 0 WHERE id = :uid"), {"uid": uid})
        session.commit()
    headers = {}
    if credential == "cookie":
        _login(api_client, uid)
    else:
        headers["X-Deskbot-Debug-Token"] = issue_debug_ws_token(uid).token
    assert api_client.get("/api/devices", headers=headers).status_code == 401
    runtime.get_runtime().device_ws.snapshot.assert_not_called()


@pytest.mark.parametrize("credential", ["cookie", "token"])
def test_tampered_credentials_are_rejected(api_client, credential):
    if credential == "cookie":
        _login(api_client)
        api_client.cookies.set("deskbot_session", api_client.cookies.get("deskbot_session") + "invalid")
        response = api_client.get("/api/devices")
    else:
        response = api_client.get("/api/devices", headers={"X-Deskbot-Debug-Token": "invalid"})
    assert response.status_code == 401
    runtime.get_runtime().device_ws.snapshot.assert_not_called()


@pytest.mark.parametrize("credential", ["cookie", "header-token", "query-token"])
def test_valid_identity_only_lists_owned_devices(api_client, credential):
    kwargs = {}
    if credential == "cookie":
        _login(api_client)
    else:
        token = issue_debug_ws_token("owner").token
        kwargs = (
            {"headers": {"X-Deskbot-Debug-Token": token}}
            if credential == "header-token"
            else {"params": {"debug_token": token}}
        )
    response = api_client.get("/api/devices", **kwargs)
    assert response.status_code == 200
    assert response.json()["devices"] == [{"device_id": "device-owner"}]


@pytest.mark.parametrize(("path", "updates", "field", "value"), SETTINGS)
@pytest.mark.parametrize("write", [False, True])
def test_other_users_device_settings_are_forbidden(api_client, path, updates, field, value, write):
    _login(api_client)
    params = {"device_id": "device-other", **(updates if write else {})}
    before = device_mapper.get_by_device_id("device-other")
    response = api_client.get(path, params=params)
    assert response.status_code == 403
    assert response.json()["error"] == "forbidden_device"
    after = device_mapper.get_by_device_id("device-other")
    assert (after.auto_reply, after.idle_mode, after.servo_mode) == (
        before.auto_reply,
        before.idle_mode,
        before.servo_mode,
    )


@pytest.mark.parametrize(("path", "updates", "field", "value"), SETTINGS)
def test_owner_can_read_and_update_device_settings(api_client, path, updates, field, value):
    _login(api_client)
    assert api_client.get(path, params={"device_id": "device-owner"}).status_code == 200
    response = api_client.get(path, params={"device_id": "device-owner", **updates})
    assert response.status_code == 200
    assert getattr(device_mapper.get_by_device_id("device-owner"), field) == value


def test_current_session_device_can_still_be_updated(api_client):
    _login(api_client, current_device_id="device-owner")
    assert api_client.get("/api/asr_auto_reply", params={"enabled": "0"}).status_code == 200
    assert device_mapper.get_auto_reply("device-owner") is False


@pytest.mark.parametrize("method", ["GET", "POST-query", "POST-body"])
def test_other_users_servo_config_is_forbidden_before_file_access(api_client, monkeypatch, method):
    _login(api_client)
    read = Mock()
    write = Mock()
    monkeypatch.setattr(web_controller, "load_servo_cfg_file", read)
    monkeypatch.setattr(web_controller, "save_servo_cfg_file", write)
    if method == "GET":
        response = api_client.get("/api/servo_config", params={"device_id": "device-other"})
    elif method == "POST-query":
        response = api_client.post("/api/servo_config?device_id=device-other", json={"presets": []})
    else:
        response = api_client.post("/api/servo_config", json={"device_id": "device-other", "presets": []})
    assert response.status_code == 403
    read.assert_not_called()
    write.assert_not_called()


def test_owner_can_save_and_read_servo_config(api_client):
    _login(api_client)
    response = api_client.post(
        "/api/servo_config",
        json={
            "device_id": "device-owner",
            "presets": [],
            "xMin": 0,
            "xMax": 180,
            "yMin": 70,
            "yMax": 110,
            "xReverse": 0,
            "yReverse": 0,
        },
    )
    assert response.status_code == 200
    response = api_client.get("/api/servo_config", params={"device_id": "device-owner"})
    assert response.status_code == 200
    assert response.json()["config"]["presets"] == []


@pytest.mark.parametrize("action", ["append", "replace", "default"])
def test_servo_dispatch_preserves_requested_queue_policy(api_client, action):
    _login(api_client)
    rt = runtime.get_runtime()
    rt.device_ws.send = AsyncMock(return_value=1)
    response = api_client.get(
        "/api/device_servo",
        params={"device_id": "device-owner", "dyaw": 2, "dpitch": 0, "xm": 1, "ym": 1, "ms": 100, "action": action},
    )
    assert response.status_code == 200 and response.json()["delivered"] == 1
    dev, seq = rt.device_ws.send.call_args.args
    assert dev == "device-owner" and seq.action.wire == action
    assert seq.req == response.json()["req"] == seq.entries[0].req


@pytest.mark.parametrize("action", ["append", "replace", "default"])
def test_animation_preview_preserves_requested_queue_policy(api_client, action):
    _login(api_client)
    rt = runtime.get_runtime()
    rt.device_ws.send = AsyncMock(return_value=1)
    response = api_client.post(
        "/api/device_pb_anim",
        json={"device_id": "device-owner", "chunk_ms": 100, "action": action, "anim": {"elements": {}}},
    )
    assert response.status_code == 200
    assert rt.device_ws.send.call_args.args[1].action.wire == action


@pytest.mark.parametrize("angle", ["nan", "inf", "-inf"])
def test_servo_rejects_nonfinite_angles_before_dispatch(api_client, angle):
    _login(api_client)
    rt = runtime.get_runtime()
    rt.device_ws.send = AsyncMock(return_value=1)
    response = api_client.get("/api/device_servo", params={"device_id": "device-owner", "dyaw": angle})
    assert response.status_code == 400
    rt.device_ws.send.assert_not_called()


def test_servo_scene_has_one_request_and_no_inline_rendering(api_client, monkeypatch):
    _login(api_client)
    def asset(name, device_id):
        assert (name, device_id) == ("curious", "device-owner")
        return {"id": "curious", "frame_ms": [80, 120]}, "test-version"

    monkeypatch.setattr(
        "deskbot_server.dao.face_asset_catalog.find_face_asset",
        asset,
    )
    rt = runtime.get_runtime()
    rt.device_ws.send = AsyncMock(return_value=1)
    response = api_client.get(
        "/api/device_servo",
        params={
            "device_id": "device-owner",
            "dyaw": 2,
            "xm": 1,
            "ym": 1,
            "ms": 100,
            "action": "append",
            "with_scene": "curious",
        },
    )
    assert response.status_code == 200
    body = response.json()
    seq = rt.device_ws.send.call_args.args[1]
    assert body["scene_req"] == body["req"] == seq.req
    assert body["scene_frames"] == 2 and body["type"] == "pb_start"
    assert seq.action.wire == "append"
    assert [b.idx for b in seq.entries] == [0, 1, 2]
    assert [b.type.wire for b in seq.entries] == ["pb_start", "pb_chunk", "pb_end"]
    assert {b.req for b in seq.entries} == {seq.req}
    assert seq.entries[0].anim[0].ms == 100  # Wait for the servo before the scene.
    assert [b.anim[0].anim_id for b in seq.entries[1:]] == ["curious", "curious"]
    assert all(not a.elements for b in seq.entries for a in b.anim)


def test_pipeline_without_device_filters_ownership_before_limit(api_client):
    _login(api_client)
    response = api_client.get("/api/pipeline_recent", params={"limit": 1})
    assert response.status_code == 200
    assert response.json()["items"] == [{"device_id": "device-owner", "seq": 2}]


def test_anonymous_post_does_not_write_servo_config(api_client, monkeypatch):
    write = Mock()
    monkeypatch.setattr(web_controller, "save_servo_cfg_file", write)
    response = api_client.post("/api/servo_config", json={"device_id": "device-owner", "presets": []})
    assert response.status_code == 401
    write.assert_not_called()


def test_other_users_pipeline_events_are_forbidden(api_client):
    _login(api_client)
    response = api_client.get("/api/pipeline_recent", params={"device_id": "device-other"})
    assert response.status_code == 403
    runtime.get_runtime().bus_service.snapshot.assert_not_called()


def test_device_access_check_rejects_anonymous_user():
    from deskbot_server.controller.auth import device_access_denied

    response = device_access_denied(None, "device-owner")
    assert response is not None
    assert response.status_code == 401


def test_health_remains_public(api_client):
    assert api_client.get("/health").status_code == 200


@pytest.mark.parametrize("count,types", [(10, ["pb_single"]), (65, ["pb_start", "pb_chunk", "pb_end"])])
def test_home_servo_preset_sent_as_one_sequence(api_client, monkeypatch, count, types):
    _login(api_client)
    steps = [{"x": 150, "y": -120, "xm": 0, "ym": 1, "ms": 100 + i} for i in range(count)]
    cfg = {"xMin": 40, "xMax": 140, "yMin": 70, "yMax": 110, "xReverse": 1,
           "presets": [{"id": "circle", "steps": steps}]}
    read = Mock(return_value=cfg)
    monkeypatch.setattr(web_controller, "load_servo_cfg_file", read)
    send = runtime.get_runtime().device_ws.send = AsyncMock(return_value=1)
    params = {"device_id": "device-other", "preset_id": "circle"}
    assert api_client.post("/api/device_servo/preset", params=params).status_code == 403
    read.assert_not_called()
    params["device_id"] = "device-owner"
    response = api_client.post("/api/device_servo/preset", params=params)
    assert response.status_code == 200
    send.assert_awaited_once()
    dev, seq = send.call_args.args
    assert dev == params["device_id"] and seq.req == response.json()["req"]
    assert [b.type.wire for b in seq.entries] == types
    assert all(len(b.servo) <= 32 and b.chunk_ms == sum(f.ms for f in b.servo) for b in seq.entries)
    assert [f.to_wire() for b in seq.entries for f in b.servo] == response.json()["steps"] == [
        {**step, "x": 40, "y": -90} for step in steps
    ]
    send.return_value = 0
    assert api_client.post("/api/device_servo/preset", params=params).status_code == 503
    params["preset_id"] = "missing"
    assert api_client.post("/api/device_servo/preset", params=params).status_code == 404


def test_public_rom_install_manifest_and_download(api_client):
    import hashlib
    from urllib.parse import urljoin

    release = api_client.get("/static/rom/index.json").json()[0]
    url = f"/static/rom/{release['directory']}/manifest.json"
    manifest = api_client.get(url).json()
    assert manifest["new_install_prompt_erase"] is True
    build, = manifest["builds"]
    assert build["chipFamily"] == "ESP32-S3"
    assert [part["offset"] for part in build["parts"]] == [0, 0x8000, 0xE000, 0x10000]
    for part in build["parts"]:
        image = api_client.get(urljoin(url, part["path"]))
        assert image.status_code == 200 and len(image.content) > 0
        # NVS occupies sectors [0x9000, 0xe000) in the Deskbot partition table.
        assert part["offset"] >= 0xe000 or part["offset"] + len(image.content) <= 0x9000
    assert hashlib.sha256(image.content).hexdigest() == release["sha256"]
    assert b"https://www.xiaowaibot.com/api/device/bootstrap\0" in image.content
    download = api_client.get(f"/firmware/{release['filename']}")
    assert download.content == image.content and "attachment" in download.headers["Content-Disposition"]
    assert api_client.get("/firmware/unpublished.bin").status_code == 404


def test_admin_flash_installs_release_from_browser(api_client):
    import hashlib
    from urllib.parse import urljoin

    _login(api_client)
    template = api_client.get("/api/pages/flash").json()["template"]
    view = api_client.get("/static/views.json", params={"page": template}).json()[template]
    assert "<deskbot-rom-install catalog>" in view and "rom-install.js" in view
    assert "服务器端编译" not in view and "/api/flash/" not in view

    release = api_client.get("/static/rom/index.json").json()[0]
    url = f"/static/rom/{release['directory']}/catalog.json"
    manifest = api_client.get(url).json()
    public = api_client.get(urljoin(url, "manifest.json")).json()
    parts = manifest["builds"][0]["parts"]
    assert parts[-1]["path"].startswith("/api/flash/roms/release:")
    for part in parts:
        res = api_client.get(urljoin(url, part["path"]))
        assert res.status_code == 200 and res.content
    assert hashlib.sha256(res.content).hexdigest() == release["sha256"]
    parts[-1]["path"] = public["builds"][0]["parts"][-1]["path"]
    assert manifest == public


def test_rom_catalog_discovers_and_sorts_version_directories(api_client, tmp_path, monkeypatch):
    import hashlib
    from deskbot_server.web import rom_releases

    monkeypatch.setattr(rom_releases, "ROM_RELEASES_DIR", tmp_path)
    root = tmp_path / "deskbot-v2"
    (root / "0.0.11").mkdir(parents=True)  # An incomplete release is invisible.
    for version in ("0.0.10", "0.0.2"):
        directory = root / version
        directory.mkdir()
        filename = f"deskbot-v2-{version}.bin"
        parts = []
        for name, offset in zip(("bootloader.bin", "partitions.bin", "boot_app0.bin", filename),
                                (0, 0x8000, 0xe000, 0x10000)):
            (directory / name).write_bytes(version.encode())
            parts.append({"path": name, "offset": offset})
        (directory / "manifest.json").write_text(json.dumps({
            "version": version, "new_install_prompt_erase": True,
            "sha256": hashlib.sha256(version.encode()).hexdigest(),
            "builds": [{"chipFamily": "ESP32-S3", "parts": parts}],
        }))
    available = api_client.get("/static/rom/index.json").json()
    assert [r["version"] for r in available] == ["0.0.10", "0.0.2"]
    for r in available:
        base = f"/static/rom/{r['directory']}/"
        manifest = api_client.get(base + "manifest.json").json()
        image = manifest["builds"][0]["parts"][-1]["path"]
        assert api_client.get(base + image).content == r["version"].encode()
        assert api_client.get("/firmware/" + r["filename"]).content == r["version"].encode()


def test_server_flash_controls_are_removed(api_client):
    _login(api_client)
    for path in ("ports", "roms", "status", "roms/build:firmware.bin/download"):
        assert api_client.get("/api/flash/" + path).status_code == 404
    for path in ("build", "upload", "cancel", "monitor/start", "monitor/send", "monitor/stop"):
        assert api_client.post("/api/flash/" + path, json={}).status_code == 404

    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with api_client.websocket_connect("/api/flash/serial/ws"):
            pytest.fail("Server serial WebSocket is still available")


def test_reminder_edit_preview_and_device_isolation(api_client):
    _login(api_client, current_device_id="device-owner")
    path = "/app/api/scheduled-tasks"
    preview = AsyncMock(return_value={"ok": True})
    runtime.get_runtime().scheduler = SimpleNamespace(preview=preview)
    body = {"description": "休息", "task_kind": "once", "run_at": "2099-12-31 09:00"}
    response = api_client.post(path, json=body)
    assert response.status_code == 200, response.text
    url = path + "/" + response.json()["task"]["id"]
    assert api_client.patch(url, json={"enabled": "false"}).status_code == 400
    assert api_client.patch(url, json={"enabled": False}).json()["task"]["enabled"] is False
    assert api_client.patch(url, json={"description": "喝水"}).json()["task"]["description"] == "喝水"
    assert api_client.post(url + "/preview", json={}).status_code == 200
    assert api_client.get(path).json()["tasks"][0]["enabled"] is False
    _login(api_client, user_id="other", current_device_id="device-other")
    assert api_client.post(url + "/preview", json={}).status_code == 404
    assert api_client.patch(url, json={"enabled": True}).status_code == 404
    assert api_client.delete(url).status_code == 404
    preview.assert_awaited_once()
