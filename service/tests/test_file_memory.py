"""SQLite memory, in-process context, privacy and realtime integration."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from deskbot_server.dao import memory_store as store
from deskbot_server.model.memory import MemoryEpochChanged, MemoryVersionConflict
from deskbot_server.service import device_data_paths, memory_consolidation
from deskbot_server.service import memory_service as memory
from deskbot_server.service.agent_tools import AgentTools
from deskbot_server.service.application.memory_session import MemorySession
from tests.test_controller_auth import _login
from tests.test_controller_auth import api_client as api_client
from tests.test_flecket import client


def person(device="robot", name="小明"):
    return memory.ensure_person(device, name, identity="voice:" + name)


def allow_speaker(session, turn):
    session.begin_turn(turn)
    session.observations[turn] = {"speaker": {"state": "found", "name": "小明", "profile_id": "小明"}}


def test_profile_memory_links_use_device_and_recognition_identity():
    face = memory.ensure_person("robot", "小林", identity="face:7")
    other = memory.ensure_person("other", "小林", identity="face:7")
    profiles = [{"person_id": 7, "name": "小林"}, {"person_id": 8, "name": "小林"}]

    linked = memory.link_profile_memories("robot", "face", profiles)
    assert [item["memory_person_id"] for item in linked] == [face["id"], None]
    assert memory.link_profile_memories("other", "face", profiles)[0]["memory_person_id"] == other["id"]
    assert memory.link_profile_memories("robot", "voice", profiles)[0]["memory_person_id"] is None


def test_same_name_and_rename_keep_stable_ids_without_paths():
    a = memory.ensure_person("robot", "小明", identity="face:1")
    linked = memory.ensure_person("robot", "小明", identity="voice:1", person_id=a["id"])
    b = memory.ensure_person("robot", "小明", identity="face:2")
    assert linked["id"] == a["id"] != b["id"]
    with pytest.raises(ValueError, match="同名"):
        memory.ensure_person("robot", "小明")
    renamed = memory.ensure_person("robot", "明明", identity="face:1", rename=True)
    assert renamed["id"] == a["id"] and "小明" in renamed["aliases"]


def test_notification_failure_does_not_change_saved_result():
    def broken(**kwargs):
        raise OSError("offline")

    unsubscribe = memory.subscribe("robot", broken)
    try:
        result = memory.add_memory("可靠保存", device_id="robot")
        assert memory.get_memory(result["id"], device_id="robot")["text"] == "可靠保存"
    finally:
        unsubscribe()


def test_erase_delivers_tool_result_before_closing_old_upstream_context():
    async def run():
        value = client()
        value.agent_tool_handler = AsyncMock(return_value={"ok": True, "reset_session": True})
        await value._complete_tools(
            {
                "id": "r",
                "status": "completed",
                "output": [
                    {
                        "type": "function_call",
                        "name": "memory_forget",
                        "call_id": "c",
                        "arguments": '{"entry_ids":["m1"]}',
                    }
                ],
            }
        )
        assert value.ws.sent[-1]["item"]["type"] == "function_call_output" and value.ws.closed
        assert not any(e["type"] == "response.create" for e in value.ws.sent)
        await value.close()

    asyncio.run(run())


def test_input_transcript_keeps_original_turn_when_arriving_late():
    async def run():
        value = client()
        value.ws.emit("input_audio_buffer.speech_started", item_id="old-item")
        old_turn = (await value.receive()).data["turn_id"]
        value.ws.emit("input_audio_buffer.speech_stopped", item_id="old-item")
        value.ws.emit("input_audio_buffer.speech_started", item_id="new-item")
        new_turn = (await value.receive()).data["turn_id"]
        value.ws.emit(
            "conversation.item.input_audio_transcription.completed", item_id="old-item", transcript="迟到的旧句"
        )
        result = await value.receive()
        assert old_turn != new_turn and result.data["turn_id"] == old_turn
        assert result.data["item_id"] == "old-item"
        await value.close()

    asyncio.run(run())


def test_tool_continuation_reads_latest_profile_without_session_snapshot():
    from deskbot_server.model.system_event import SystemEvent

    p = person()
    original = memory.add_memory("喜欢摄影", device_id="robot", person_id=p["id"])
    event = SystemEvent.create(
        "perception_snapshot", "e", "perception", {"speaker": {"state": "found", "name": "小明", "profile_id": "小明"}}
    )

    async def run():
        value = client()
        value._session_instructions = "固定人设"
        value._remember_event(event, 0)

        async def context(turn_id, event, **kwargs):
            return memory.person_context("robot", event.as_dict()["data"])

        value.memory_context_provider = context
        value._memory_context = await context(None, event)
        memory.update_memory(original["id"], "喜欢画画", device_id="robot")
        value.agent_tool_handler = AsyncMock(return_value={"ok": True})
        await value._complete_tools(
            {
                "id": "r",
                "status": "completed",
                "metadata": {"system_event_id": "e"},
                "output": [{"type": "function_call", "name": "memory_search", "call_id": "read", "arguments": "{}"}],
            }
        )
        instructions = value.ws.sent[-1]["response"]["instructions"]
        assert "喜欢画画" in instructions and "喜欢摄影" not in instructions
        assert value._session_instructions == "固定人设"
        await value.close()

    asyncio.run(run())


def test_expired_speaker_observation_cannot_load_private_profile_on_continuation():
    from deskbot_server.model.system_event import SystemEvent
    from deskbot_server.service.moss_live_service import FlecketBridge

    event = SystemEvent.create(
        "perception_snapshot",
        "expired-speaker",
        "perception",
        {
            "speaker": {
                "state": "found",
                "name": "小明",
                "profile_id": "小明",
                "expires_at": "2020-01-01T00:00:00+00:00",
            }
        },
    )

    async def run():
        recorder = SimpleNamespace(context=AsyncMock(return_value="context"))
        bridge = SimpleNamespace(memory=recorder)
        await FlecketBridge._memory_context_for_turn(bridge, "turn", event)
        assert recorder.context.call_args.args[1]["speaker"] == {"state": "stale"}

    asyncio.run(run())


def test_closed_memory_collects_and_returns_nothing():
    async def run():
        session = MemorySession("robot", enabled=False)
        await session.start()
        allow_speaker(session, "closed")
        session.offer("input.transcript.done", {"text": "我喜欢咖啡", "turn_id": "closed"})
        assert await session.prepare("closed", session.observations["closed"]) == ""
        assert await session.context("closed", session.observations["closed"]) == ""
        await session.close()

    asyncio.run(run())
    assert not (device_data_paths.DATA_DIR / "robot" / "memory").exists()


def test_moss_refresh_uses_same_turn_speaker_and_private_snapshot(monkeypatch):
    from deskbot_server.model.system_event import SystemEvent
    from deskbot_server.service.moss_live_service import MossLiveBridge
    from deskbot_server.service.system_event_service import PerceptionEvents

    owner = person()
    another = person(name="小红")
    memory.add_memory("喜欢咖啡的香味", device_id="robot", person_id=owner["id"])
    memory.add_memory("我的咖啡是朋友送的", device_id="robot", person_id=another["id"])
    turn = "moss-turn"
    event = SystemEvent.create(
        "perception_snapshot",
        "observed",
        "perception",
        {"speaker": {"name": owner["name"], "state": "found", "profile_id": owner["name"]}},
    )
    monkeypatch.setattr(PerceptionEvents, "for_turn", AsyncMock(return_value=event))

    async def run():
        recorder = MemorySession("robot")
        await recorder.start()
        try:
            recorder.begin_turn(turn)
            recorder.offer("input.transcript.done", {"turn_id": turn, "text": "我上次为什么喜欢咖啡？"})
            client = SimpleNamespace(refresh_memory_context=AsyncMock())
            bridge = SimpleNamespace(
                device_id="robot",
                memory=recorder,
                agent_preferences=SimpleNamespace(memory=True),
                perception_events=PerceptionEvents("robot"),
                voiceprint=SimpleNamespace(request_id=turn),
                client=client,
                closed=False,
            )
            await MossLiveBridge._moss_memory_context(bridge, turn)
            context = client.refresh_memory_context.await_args.args[0]
            assert "香味" in context and "朋友送的" not in context
        finally:
            await recorder.close()

    asyncio.run(run())


def test_old_memory_stays_out_of_runtime_across_restarts():
    from deskbot_server.db.engine import init_engine
    from deskbot_server.db.init_db import init_database
    from deskbot_server.service.device_identity_service import ensure_device_identity

    ensure_device_identity("robot")
    with init_engine().begin() as db:
        db.exec_driver_sql("CREATE TABLE device_memory (device_id TEXT, text TEXT)")
        db.exec_driver_sql("INSERT INTO device_memory VALUES ('robot', '旧资料')")
    root = device_data_paths.DATA_DIR / "robot"
    (root / "memory").mkdir(parents=True, exist_ok=True)
    for path in ["user_memory.json", "memory/person_A.txt", "memory/chat_20261211.txt", "memory/_memory_state.json"]:
        (root / path).write_text("旧资料，禁止解析和修改")
    for _ in range(2):
        store.evict("robot")
        init_database()
        memory.preload("robot")
        assert memory.list_memory_for_device("robot") == []
        with init_engine().connect() as db:
            assert db.exec_driver_sql("SELECT text FROM device_memory").scalar_one() == "旧资料"
        assert all(f.read_text() == "旧资料，禁止解析和修改" for f in root.rglob("*") if f.is_file())


def test_owner_crud_public_private_and_removed_daily(api_client):
    _login(api_client, current_device_id="device-owner")
    base = "/app/api/memory/"
    assert api_client.get(base + "chat").status_code == 404
    assert api_client.get(base + "documents/daily").status_code == 404
    p = api_client.post(base + "profiles", json={"name": "明明"}).json()["person"]
    for pid in ("shared", p["id"]):
        url = base + "people/" + pid
        write = url + "/entries"
        data = dict(action="save", version=0, text="正在开发小歪", section="项目")
        assert api_client.post(write + "?device_id=device-other", json=data).status_code == 403
        r = api_client.post(write, json=data).json()
        assert r["ok"] and r["entry"]["expires_at"]
        assert api_client.post(write, json=data).status_code == 409
        data.update(version=1, entry_id=r["entry"]["id"], permanent=True, text="已经组装")
        assert api_client.post(write, json=data).json()["entry"]["expires_at"] is None
        assert api_client.post(write, json=dict(data, action="complete", version=2)).json()["ok"]
        assert api_client.get(url).json()["person"]["entries"][0]["status"] == "completed"
        assert api_client.post(write, json=dict(action="clear", version=3)).status_code == 400
        assert api_client.post(write, json=dict(action="clear", version=3, confirm=pid)).json()["ok"]
        assert not api_client.get(url).json()["person"]["entries"]


def test_private_scope_budget_no_sql_or_disk_in_turn(monkeypatch):
    pid = person()["id"]
    memory.update_person("robot", pid, section="爱好", text="喜欢摄影")
    memory.update_person("robot", pid, section="基本信息", text="长" * 500)
    memory.update_person("robot", "shared", section="基本信息", text="客厅有猫")

    async def run():
        session = MemorySession("robot")
        await session.start()
        allow_speaker(session, "turn")
        with monkeypatch.context() as patch:

            def forbidden(*args, **kwargs):
                raise AssertionError("I/O in realtime context")

            patch.setattr(store, "new_session", forbidden)
            patch.setattr(store, "device_guard", forbidden)
            async with asyncio.timeout(0.05):
                data = await session.prepare("turn", session.observations["turn"])
                assert "喜欢摄影" in data and "客厅有猫" in data and len(data) <= 300
                for observation in (
                    {},
                    {"camera": {"people": [{"recognized": True, "name": "小明"}]}},
                    {"speaker": {"profile_id": "other", "name": "小明", "state": "found"}},
                ):
                    ctx = await session.prepare("other", observation)
                    assert "喜欢摄影" not in ctx and "客厅有猫" in ctx
        await session.close()

    asyncio.run(run())
    store.evict("robot")
    assert memory.read_person("robot", pid)["entries"]
    assert not (device_data_paths.DATA_DIR / "robot" / "memory").exists()


def test_async_assignment_exact_turn_no_transcripts(monkeypatch):
    monkeypatch.delenv("DESKBOT_MEMORY_EXTRACTOR", raising=False)
    pid = person()["id"]

    async def run():
        session = MemorySession("robot")
        await session.start()
        session.offer("input.transcript.done", dict(turn_id="old", text="我喜欢牛奶"))
        session.offer("input.transcript.done", dict(turn_id="new", text="我喜欢咖啡"))
        session.offer("output.transcript.done", dict(turn_id="new", text="我喜欢音乐"))
        session.offer("input.transcript.done", dict(turn_id="new", item_id="x", text="如果我喜欢可乐"))
        session.offer("input.transcript.done", dict(turn_id="new", item_id="y", text="我今天头疼"))
        session.offer("input.transcript.done", dict(turn_id="new", item_id="z", text="我喜欢游泳吗？"))
        session.begin_turn("new")
        await session.prepare("new", {"speaker": {"name": "小明", "profile_id": "小明", "state": "found"}})
        await session.close()

    asyncio.run(run())
    assert [r["text"] for r in memory.read_person("robot", pid)["entries"]] == ["喜欢咖啡"]
    assert not (device_data_paths.DATA_DIR / "robot" / "memory").exists()


def test_epoch_invalidates_delayed_extraction():
    pid = person()["id"]
    epoch = memory.memory_epoch("robot")
    row = memory.add_memory("喜欢摄影", device_id="robot", person_id=pid)
    memory.manage_entries("robot", pid, [row["id"]])
    with pytest.raises(MemoryEpochChanged):
        memory.update_person("robot", pid, section="爱好", text="喜欢摄影", expected_epoch=epoch)
    with pytest.raises(MemoryEpochChanged):
        memory.ensure_person("robot", "旧人", expected_epoch=epoch)
    assert not memory.read_person("robot", pid)["entries"]


def test_version_dedupe_correction_and_sensitive_policy():
    pid = person()["id"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(
            pool.map(
                lambda _: memory.update_person("robot", pid, section="偏好", text="喜欢咖啡", request_key="key"),
                range(4),
            )
        )
    assert len({r["entry"]["id"] for r in rows}) == 1
    with pytest.raises(MemoryVersionConflict):
        memory.update_person("robot", pid, section="偏好", text="喜欢茶", expected_version=0)
    memory.update_person("robot", pid, section="偏好", text="不喜欢咖啡", expected_version=1)
    assert len(memory.read_person("robot", pid)["entries"]) == 1
    assert not memory.update_person("robot", pid, section="偏好", text="喜欢咖啡", source="auto")["saved"]
    for text in ("我现在感冒了", "密码是123", "API KEY: test"):
        with pytest.raises(ValueError):
            memory.update_person("robot", pid, section="偏好", text=text)
    memory.update_person("robot", pid, section="健康", text="我感冒了", allow_sensitive=True)
    obs = {"speaker": {"name": "小明", "profile_id": "小明", "state": "found"}}
    assert "感冒" not in memory.person_context("robot", obs, question="感冒")
    assert "感冒" in memory.person_context("robot", obs, question="感冒", sensitive=True)


def test_expired_status_purge_and_review():
    from deskbot_server.db.models import MemoryEntry

    pid = person()["id"]
    for section in ("健康", "项目"):
        saved = memory.update_person("robot", pid, section=section, text=section, allow_sensitive=True)
        with store.write("robot") as (db, state):
            db.get(MemoryEntry, ("robot", saved["entry"]["id"])).expires_at = "2020-01-01T00:00:00+08:00"
    assert not memory.read_person("robot", pid)["entries"]
    store.purge_expired()
    assert [e["section"] for e in memory.read_person("robot", pid, include_history=True)["entries"]] == ["项目"]


def test_model_batch_evidence_and_forget_inflight(monkeypatch):
    pid = person()["id"]
    monkeypatch.setenv("DESKBOT_MEMORY_EXTRACTOR", "system")

    async def run():
        start = asyncio.Event()
        finish = asyncio.Event()

        async def model(lines, existing):
            start.set()
            await finish.wait()
            return [dict(index=0, quote="喜欢潜水", section="爱好", importance=4, text="喜欢潜水")]

        monkeypatch.setattr(memory_consolidation, "model_facts", model)
        session = MemorySession("robot")
        await session.start()
        allow_speaker(session, "turn")
        for i in range(5):
            session.offer("input.transcript.done", dict(turn_id="turn", item_id=str(i), text="我很喜欢潜水"))
        await asyncio.wait_for(start.wait(), 2)
        async with asyncio.timeout(0.05):
            await session.prepare("turn", session.observations["turn"])
        memory.manage_entries("robot", pid, [], action="clear")
        finish.set()
        await session.close()

    asyncio.run(run())
    assert not memory.read_person("robot", pid)["entries"]


def test_greeting_gap_and_care_are_bounded():
    import time
    from datetime import datetime, timedelta

    from deskbot_server.model.memory import MEMORY_TZ

    pid = person()["id"]
    memory.ensure_person("robot", "小明", identity="face:9", person_id=pid)
    epoch = memory.memory_epoch("robot")
    stamp = time.time()
    memory.note_interaction("robot", stamp, epoch)
    assert not memory.reserve_face_greeting("robot", stamp + 1, expected_epoch=epoch)[0]
    assert memory.reserve_face_greeting("robot", stamp + 1801, expected_epoch=epoch)[0]
    yesterday = (datetime.now(MEMORY_TZ) - timedelta(days=1)).isoformat()
    for i in range(3):
        memory.update_person("robot", pid, section="项目", text="项目" + str(i), observed_at=yesterday)
    assert not memory.reserve_care("robot", "other", stamp, epoch)
    one = memory.reserve_care("robot", 9, stamp, epoch)
    two = memory.reserve_care("robot", 9, stamp, epoch)
    assert one and two and one != two and not memory.reserve_care("robot", 9, stamp, epoch)


def test_guest_cannot_request_another_person():
    me = person()
    guest = memory.ensure_person("robot", "小明", identity="voice:9")
    row = memory.add_memory("喜欢潜水", device_id="robot", person_id=me["id"])

    async def run():
        session = MemorySession("robot")
        await session.start()
        session.begin_turn("guest")
        agent = AgentTools(
            "robot", SimpleNamespace(memory=session, client=SimpleNamespace(_turn_id="guest"), _current=lambda g: True)
        )
        for speaker in ({}, {"state": "found", "name": "小明", "profile_id": "9"}):
            await session.prepare("guest", {"speaker": speaker})
            for name, args in (
                ("memory_search", {"person_id": me["id"]}),
                ("memory_save", {"person_id": me["id"], "section": "偏好", "text": "不喜欢潜水"}),
                ("memory_forget", {"entry_ids": [row["id"]], "expected_version": 0}),
            ):
                result = await agent.execute(name, args, call_id="guest", response_id="r", generation=0)
                assert not result["ok"]
        await session.close()

    asyncio.run(run())
    assert not memory.read_person("robot", guest["id"])["entries"]
    assert memory.get_memory(row["id"], device_id="robot")


def test_disabling_auto_drops_uncommitted_profile_update(monkeypatch):
    from deskbot_server.service import conversation_service

    async def scenario():
        pid = person()["id"]
        session = MemorySession("robot")
        await session.start()
        allow_speaker(session, "a")
        session.offer("input.transcript.done", {"turn_id": "a", "text": "我喜欢拍照"})
        assert session.pending
        monkeypatch.setattr(conversation_service, "reconnect_conversation", AsyncMock())
        await conversation_service.save_agent_preferences("robot", {"memory_auto": False})
        await session.close()
        assert memory.read_person("robot", pid)["entries"] == []

    asyncio.run(scenario())


def test_owner_rebinds_registered_voice_without_copying_facts(api_client):
    from deskbot_server.db.engine import new_session
    from deskbot_server.db.models import DeviceProfileVoice

    did = "device-owner"
    _login(api_client, current_device_id=did)
    with new_session() as db, db.begin():
        row = DeviceProfileVoice(device_id=did, name="同名", descriptor="[1.0]")
        db.add(row)
        db.flush()
        voice_id = row.id
    existing = memory.ensure_person(did, "同名", identity="face:8")
    original = memory.preload(did)
    observation = {"speaker": {"name": "同名", "profile_id": voice_id, "state": "found"}}
    old = memory.resolve_speaker(did, observation)
    assert old["id"] != existing["id"]
    memory.update_person(did, old["id"], section="偏好", text="偏好果汁")
    item = next(p for p in api_client.get("/app/api/voice-profiles").json()["profiles"] if p["id"] == voice_id)
    assert item["memory_person_id"] == old["id"]
    url = "/app/api/memory/people/" + existing["id"] + "/entries"
    data = dict(action="bind", version=0, mode="voice", profile_id=voice_id, previous=old["id"])
    assert api_client.post(url, json=data).status_code == 200
    assert api_client.post(url, json=data).status_code == 409
    assert memory.resolve_speaker(did, observation, expected_epoch=original) is None
    assert memory.resolve_speaker(did, observation)["id"] == existing["id"]
    assert "果汁" not in memory.person_context(did, observation)
    assert len(memory.read_person(did, old["id"])["entries"]) == 1
