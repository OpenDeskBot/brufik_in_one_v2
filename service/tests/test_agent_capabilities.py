from __future__ import annotations

import asyncio
import io
import json
import shutil
import wave
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from deskbot_server.dao import device_mapper, scheduled_task_mapper
from deskbot_server.dao import media_asset_store as media_store
from deskbot_server.service import media_library, scheduled_task_service
from deskbot_server.service.agent_tools import AgentTools
from deskbot_server.service.application.external_reminder_scheduler import ExternalReminderScheduler
from deskbot_server.service.device_ws_service import DeviceWsService, _DeviceEntry
from tests.test_controller_auth import _login
from tests.test_controller_auth import api_client as api_client


def image_bytes():
    out = io.BytesIO()
    Image.new("RGB", (40, 20), (255, 0, 0)).save(out, format="PNG")
    return out.getvalue()


def audio_bytes():
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(b"\x01\x00" * 3200)
    return out.getvalue()


def fake_agent(did="robot"):
    bridge = SimpleNamespace(_current=lambda gen: gen == 0, rom_command=AsyncMock(return_value={"ok": True, "volume": 45}),
                             media_tool=AsyncMock(return_value={"ok": True}))
    return AgentTools(did, bridge)


def identified_agent(did="robot"):
    from deskbot_server.service.application.memory_session import MemorySession

    agent = fake_agent(did)
    session = MemorySession(did)
    session.begin_turn("turn")
    session.observations["turn"] = {"speaker": {"state": "found", "name": "小明", "profile_id": "1"}}
    agent.bridge.memory = session
    agent.bridge.client = SimpleNamespace(_turn_id="turn")
    return agent


async def execute(agent, name, args, call_id="test-call"):
    return await agent.execute(name, args, call_id=call_id, response_id="r", generation=0)


def test_agent_memory_is_persistent_idempotent_and_device_scoped():
    from deskbot_server.service import memory_service as memory

    person = memory.ensure_person("robot", "小明", identity="voice:1")
    source = memory.record_chat_event("robot", kind="user", text="我喜欢爵士乐", external_id="source", person_id=person["id"])
    async def run():
        agent = identified_agent()
        args = {"person_id": person["id"], "section": "爱好", "text": "喜欢爵士乐", "source_ids": [source["id"]], "expected_version": 0}
        first = await execute(agent, "person_update", args)
        second = await execute(agent, "person_update", args)
        assert first["entry"]["id"] == second["entry"]["id"]
        mid = first["entry"]["id"]
        assert "爵士乐" not in agent.instructions()
        other = identified_agent("other")
        assert not (await execute(other, "person_read", {"person_id": person["id"]}))["ok"]
        assert not (await execute(other, "memory_forget", {"entry_ids": [mid]}))["ok"]
        updated = await execute(agent, "person_update", {**args, "text": "喜欢钢琴", "entry_id": mid, "expected_version": 1}, call_id="update")
        assert updated["ok"]
        assert (await execute(agent, "person_read", {"person_id": person["id"]}))["person"]["entries"][0]["text"] == "喜欢钢琴"
        assert (await execute(agent, "memory_forget", {"entry_ids": [updated["entry"]["id"]]}))["ok"]
        assert not (await execute(agent, "person_read", {"person_id": person["id"]}))["person"]["entries"]
    asyncio.run(run())


def test_relative_reminder_keeps_seconds_and_cannot_cross_devices(monkeypatch):
    now = datetime(2026, 11, 17, 16, 22, 47, tzinfo=timezone(timedelta(hours=8)))
    monkeypatch.setattr(scheduled_task_service, "cst_now", lambda: now)

    async def run():
        task = await execute(fake_agent(), "schedule_task", {"action": "create", "task": "喝水", "task_kind": "once", "delay_seconds": 20})
        expected = now + timedelta(seconds=20)
        actual = datetime.fromisoformat(task["next_run_at"]).replace(tzinfo=expected.tzinfo)
        assert actual == expected
        denied = await execute(fake_agent("other"), "schedule_task", {"action": "delete", "id": task["id"]})
        assert denied["ok"] is False
    asyncio.run(run())


def test_memory_write_refreshes_agent_context_and_quiet_server_tool():
    from deskbot_server.service import memory_service as memory

    person = memory.ensure_person("robot", "小明", identity="voice:1")
    source = memory.record_chat_event("robot", kind="user", text="我喜欢钢琴", external_id="source", person_id=person["id"])
    async def run():
        agent = identified_agent()
        refresh = AsyncMock()
        agent.bridge.client.refresh_agent_instructions = refresh
        result = await execute(agent, "person_update", {"person_id": person["id"], "section": "爱好", "text": "喜欢钢琴",
                              "source_ids": [source["id"]], "expected_version": 0, "speak": False})
        assert result["ok"] and result["speak"] is False
        refresh.assert_not_awaited()
        assert "喜欢钢琴" in memory.person_context("robot", agent.bridge.memory.observations["turn"])
        removed = await execute(agent, "get_current_time", {"speak": False})
        assert not removed["ok"] and removed["speak"] is False
    asyncio.run(run())


def test_scheduler_recovers_running_reminders_after_restart():
    task = scheduled_task_service.create_scheduled_task("robot", "恢复提醒", delay_seconds=1)
    assert scheduled_task_mapper.claim(task["id"]) == 1
    assert scheduled_task_mapper.recover_running() == 1
    assert scheduled_task_mapper.get(task["id"]).status == "active"
    assert scheduled_task_mapper.recover_running() == 0


def test_media_upload_requires_login_and_device_ownership(api_client):
    assert api_client.get("/api/device-media").status_code == 401
    _login(api_client, current_device_id="device-owner")
    response = api_client.post("/api/device-media", data={"kind": "image", "title": "红色图片"},
                               files={"file": ("red.png", image_bytes(), "image/png")})
    assert response.status_code == 200, response.text
    asset = response.json()["asset"]
    assert (asset["width"], asset["height"]) == (284, 240)
    raw = media_store.asset_path("device-owner", asset["id"], "rgb565").read_bytes()
    assert len(raw) == 284 * 240 * 2
    assert b"\x00\xf8" in raw  # RGB565 little-endian red.
    assert api_client.get(f'/api/device-media/{asset["id"]}/file').headers["content-type"] == "image/png"
    assert api_client.get(f'/api/device-media/{asset["id"]}/file?device_id=device-other').status_code == 403
    assert api_client.post("/api/device-media?device_id=device-other", data={"kind": "image"},
                           files={"file": ("red.png", image_bytes(), "image/png")}).status_code == 403
    assert api_client.delete(f'/api/device-media/{asset["id"]}').status_code == 200
    assert api_client.get(f'/api/device-media/{asset["id"]}/file').status_code == 404


def test_media_api_five_mb_boundary(api_client):
    _login(api_client, current_device_id="device-owner")
    limit = 5 * 1024 * 1024
    data = image_bytes().ljust(limit, b"\0")
    for payload, expected_status in ((data, 200), (data + b"x", 400)):
        response = api_client.post("/api/device-media", data={"kind": "image"},
                                   files={"file": ("limit.png", payload, "image/png")})
        assert response.status_code == expected_status, response.text
    assert "5 MB" in response.json()["error"]
    assert len(media_store.list_assets("device-owner")) == 1


def test_media_quota_for_simultaneous_uploads():
    for number in range(99):
        media_store.save("robot", {"id": f"{number:032x}", "kind": "image", "title": str(number)})

    def upload_last_slot(_):
        try:
            return media_library.upload("robot", "image", "最后一张", image_bytes())["id"]
        except ValueError as exc:
            assert "100" in str(exc)
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(upload_last_slot, range(2)))
    assert results.count(None) == 1
    folder = media_store.directory("robot")
    assert len(list(folder.glob("*.json"))) == 100
    assert len(list(folder.glob("*.png"))) == len(list(folder.glob("*.rgb565"))) == 1
    media_library.upload("another-robot", "image", "照片", image_bytes())
    media_store.delete("robot", next(asset_id for asset_id in results if asset_id))
    assert upload_last_slot(0)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg is unavailable")
def test_music_upload_normalizes_to_device_audio():
    item = media_library.upload("robot", "music", "测试音乐", audio_bytes())
    assert item["duration_ms"] == 200
    with wave.open(str(media_store.asset_path("robot", item["id"], "wav")), "rb") as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getnframes()) == (1, 2, 16000, 3200)
    with pytest.raises(ValueError):
        media_store.get("someone-else", item["id"])


def test_invalid_media_and_paths_are_rejected():
    with pytest.raises(ValueError):
        media_library.upload("robot", "image", "bad", b"not an image")
    with pytest.raises(ValueError):
        media_store.asset_path("robot", "../global/web_secret_key", "json")


def test_rom_volume_requires_real_matching_receipt_and_persists(api_client, monkeypatch):
    async def run():
        DeviceWsService.reset_instance()
        hub = DeviceWsService()
        hub._devices["device-owner"] = _DeviceEntry(device_id="device-owner", ws=object(), generation=5, capabilities={"rom_tools_v1"})
        sent = []

        async def send(entry, wire, **kwargs):
            assert entry is hub._devices["device-owner"]
            did = entry.device_id
            command = json.loads(wire)
            sent.append(command)
            hub.accept_rom_result(did, {"id": "wrong", "ok": True, "status": "completed", "volume": 99})
            hub.accept_rom_result(did, {"id": command["id"], "ok": True, "status": "completed", "volume": 45})
            return True

        monkeypatch.setattr(hub, "_enqueue_dl", send)
        stale = await hub.rom_command("device-owner", "volume", {"action": "adjust", "value": -10}, expected_generation=4)
        assert stale["status"] == "cancelled" and not sent
        result = await hub.rom_command("device-owner", "volume", {"action": "adjust", "value": -10})
        assert result["ok"] and result["volume"] == 45
        assert device_mapper.get_by_device_id("device-owner").volume == 45
        assert not hub._devices["device-owner"].rom_waiters
        assert sent[0]["arguments"]["value"] == -10
        monkeypatch.setattr(hub, "_enqueue_dl", AsyncMock(return_value=True))
        timeout = await hub.rom_command("device-owner", "volume", {"action": "get"}, timeout=.01)
        assert not timeout["ok"]
    asyncio.run(run())


@pytest.mark.parametrize("played", [False, True])
def test_scheduler_uses_external_agent_and_only_completes_after_playback(monkeypatch, played):
    now = scheduled_task_service.cst_now()
    task = scheduled_task_service.create_scheduled_task("robot", "该喝水了", delay_seconds=1)
    monkeypatch.setattr(scheduled_task_service, "cst_now", lambda: now+timedelta(seconds=2))
    announce = AsyncMock(return_value={"ok": played})
    hub = SimpleNamespace(_devices={"robot": SimpleNamespace(conversation_session=SimpleNamespace(announce=announce))})
    monkeypatch.setattr("deskbot_server.service.application.external_reminder_scheduler.get_auto_reply", lambda did: True)

    async def run():
        scheduler = ExternalReminderScheduler(hub)
        await scheduler.tick()
        await asyncio.gather(*list(scheduler._workers))
        stored = scheduled_task_mapper.get(task["id"])
        assert stored.status == ("completed" if played else "active")
        announce.assert_awaited_once_with("该喝水了", task_id=task["id"], scheduled_at=task["next_run_at"])
        assert not scheduler._devices
    asyncio.run(run())
