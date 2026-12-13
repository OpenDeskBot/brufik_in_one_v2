import asyncio
import json
import math

import pytest

from deskbot_server.dao import memory_store
from deskbot_server.service import memory_service as memory
from deskbot_server.service import people_service as people
from deskbot_server.service.application import voice_snapshot_cache as voices
from deskbot_server.service.application.face_tracker import FaceTracker
from deskbot_server.service.system_event_service import PerceptionEvents
from deskbot_server.service.user_service import UserService
from tests.web_test_client import WebTestClient

DID = "family"


def vector(x=1, dim=256):
    return [x, math.sqrt(1 - x * x)] + [0.0] * (dim - 2)


def voice(x=1, name="甲", **kw):
    return people.enroll(DID, "voice", name, vector(x), 0.5, **kw)


def test_replaced_face_does_not_inherit_identity():
    tr = FaceTracker(device_id=DID)
    a, b = vector(1, 512), vector(0, 512)
    tr._profiles = [dict(id=1, name="甲", descriptor=a), dict(id=2, name="乙", descriptor=b)]

    def tag(desc):
        return tr.assign_ids([dict(landmarks=[dict(name="nose", x=7, y=10)], embedding=desc)])[0]

    first = tag(a)
    second = tag(b)
    assert first["face_id"] != second["face_id"] and second["person_name"] == "乙"
    assert "person_name" not in tag([0.0, 0.0, 1.0] + [0.0] * 509)
    assert tag(a)["person_name"] == "甲"
    tr._profiles = []
    assert "person_name" not in tag(a)


def test_same_voice_repeated_is_one_person_and_conflict_rolls_back():
    a = voice()
    b = voice(0.63)
    assert a["memory_person_id"] == b["memory_person_id"]
    assert b["id"] == voice(0.63)["id"]
    with pytest.raises(ValueError):
        voice(0)
    with pytest.raises(ValueError):
        voice(1, "其他")
    data = people.directory(DID)
    assert len(data["people"]) == 1 and len(data["people"][0]["voice"]) == 2
    assert "descriptor" not in json.dumps(data)
    assert people.directory("other")["people"] == []
    with pytest.raises(ValueError):
        people.manage("other", dict(action="edit", person_id=a["memory_person_id"], name="改名"))


def test_merge_memory_samples_and_delete():
    pid = voice()["memory_person_id"]
    fid = people.enroll(DID, "face", "乙", vector(1, 512), 0.42)["memory_person_id"]
    for i, p in enumerate([pid, fid]):
        memory.update_person(DID, p, section="基本信息", text=f"我叫{i}", key="name")
    memory.update_person(DID, fid, section="爱好", text="喜欢游泳")
    version = memory.read_person(DID, fid)["version"]
    people.manage(DID, dict(action="merge", person_id=fid, target_id=pid, version=version, confirm=fid))
    (row,) = people.directory(DID)["people"]
    assert row["memory_count"] == 2 and row["voice"] and row["face"]
    assert {e["text"] for e in memory.read_person(DID, pid)["entries"]} == {"我叫0", "喜欢游泳"}
    people.manage(DID, dict(action="edit", person_id=pid, name="明", relationship="家人"))
    assert people.face_profile_service.load_face_profiles(device_id=DID)[0]["name"] == "明"
    assert people.voice_profile_service.load_voice_profiles(device_id=DID)[0]["name"] == "明"
    people.manage(DID, dict(action="remove_sample", person_id=pid, kind="voice", sample_id=row["voice"][0]))
    assert not any(k.startswith("voice:") for k in memory_store.load(DID).identities)
    version = memory.read_person(DID, pid)["version"]
    people.manage(DID, dict(action="delete", person_id=pid, confirm=pid, version=version))
    assert not people.directory(DID)["people"] and not people.directory(DID)["unlinked"]
    assert not memory_store.load(DID).identities
    assert voice()["memory_person_id"] != pid


def test_short_sample_and_no_previous_turn_reuse():
    try:
        voices.store_voice_sample(DID, "a", vector(), voiced_ms=400)
        with pytest.raises(ValueError, match="太短"):
            voices.take_voice_sample(DID)
        assert voices.take_voice_sample(DID, request_id="b") is None
    finally:
        voices.clear_device(DID)


def test_continuity_is_not_a_private_memory_grant():
    a = voice()
    pid = a["memory_person_id"]
    fid = people.enroll(DID, "face", "甲", vector(1, 512), 0.42, person_id=pid)["id"]
    camera = dict(count=1, people=[dict(profile_id=str(fid), recognized=True, confidence=0.8)])
    observer = PerceptionEvents(DID)
    speaker = dict(profile_id=str(a["id"]), name="甲", state="found", confidence=0.55)
    observer._combine("1", speaker, camera, 10)
    assert memory.resolve_speaker(DID, dict(speaker=speaker))["id"] == pid
    short = dict(state="pending")
    observer._combine("2", short, camera, 12)
    assert short["continuity_hint"] and not memory.resolve_speaker(DID, dict(speaker=short))
    observer._combine("3", speaker, {}, 13)
    assert not memory.resolve_speaker(DID, dict(speaker=speaker))
    unknown = dict(state="unknown")
    observer._combine("4", unknown, camera, 25)
    assert "continuity_hint" not in unknown


def test_owned_directory_http():
    from deskbot_server.web.app import create_app
    from tests.device_bind_helpers import bind_device_online

    user = UserService().register("people@example.com", "password1234")
    bind_device_online(user.id, DID)
    client = WebTestClient(create_app())
    client.post("/login", data={"email": "people@example.com", "password": "password1234"})
    client.post("/app/api/devices/select", json={"device_id": DID})
    assert client.get("/app/api/people?device_id=other").status_code == 403
    assert client.post("/app/api/people?device_id=other", json={"action": "create", "name": "甲"}).status_code == 403
    res = client.post("/app/api/people", json=dict(action="create", name="甲", relationship="家人"))
    pid = res.json()["person_id"]
    voice(person_id=pid)
    data = client.get("/app/api/people").json()
    assert data["people"][0]["relationship"] == "家人" and data["people"][0]["voice"]
    assert client.get("/my/people").status_code == 200


def test_wait_deadline_and_stats():
    from deskbot_server.service import recognition_stats as stats

    async def run():
        sid = voice()["id"]
        stats.record(DID, "voice", [sid], 25)
        await asyncio.gather(*stats._pending)
        data = people.directory(DID)
        assert data["people"][0]["last_seen"]
        assert data["stats"]["voice"]["matched"] == 1
        latest = data["stats"]["voice"]["latest"]
        assert latest["name"] == "甲"
        stats.review(DID, "voice", latest["token"], False)
        assert stats.summary(DID)["voice"]["errors"] == 1
        with pytest.raises(ValueError):
            stats.review(DID, "voice", latest["token"], True)
        stats.clear(DID)

    asyncio.run(run())


def test_joint_enrollment_uses_only_this_turn_and_one_face(monkeypatch):
    from types import SimpleNamespace

    from deskbot_server.service.agent_perception import AgentPerception
    from deskbot_server.service.application import face_snapshot_cache as faces
    from deskbot_server.service.camera_face_service import CameraFaceRuntime, CameraFaceService
    from deskbot_server.service.voiceprint_service import VoiceprintRuntime, VoiceprintService

    monkeypatch.setattr(VoiceprintService(), "_runtime", VoiceprintRuntime(mode="vpr"))
    monkeypatch.setattr(VoiceprintService(), "_client", object())
    monkeypatch.setattr(CameraFaceService(), "_runtime", CameraFaceRuntime())
    bridge = SimpleNamespace(client=SimpleNamespace(_turn_id="t"), _current=lambda _: True)
    agent = AgentPerception(DID, bridge)
    seq = voices.begin_identification(DID, "t")
    voices.finish_identification(DID, seq, state="unknown")
    voices.store_voice_sample(DID, "t", vector(), voiced_ms=2200)
    one = dict(face_id=1, embedding=vector(1, 512))

    async def run():
        v = await agent.execute("register_voiceprint", {"name": "甲"}, generation=1)
        args = {"name": "甲", "person_id": v["person_id"]}
        faces.update_device_faces(DID, [one, dict(face_id=2, embedding=vector(0, 512))])
        with pytest.raises(ValueError):
            await agent.execute("register_face", args, generation=1)
        faces.update_device_faces(DID, [one])
        f = await agent.execute("register_face", args, generation=1)
        assert f["person_id"] == v["person_id"]
        assert len(people.directory(DID)["people"]) == 1
        bridge.client._turn_id = "other"
        with pytest.raises(ValueError):
            await agent.execute("register_face", args, generation=1)

    try:
        asyncio.run(run())
    finally:
        faces.clear_device(DID)
        voices.clear_device(DID)


def test_wait_for_slow_engine_keeps_response_budget(monkeypatch):
    from deskbot_server.service.voiceprint_service import VoiceprintService

    monkeypatch.setattr(VoiceprintService, "enabled", lambda _: True)

    async def run():
        async with asyncio.timeout(0.16):
            event = await PerceptionEvents(DID).for_turn("absent")
        assert event.as_dict()["data"]["speaker"] == {"state": "pending"}

    asyncio.run(run())


def test_rename_and_delete_legacy_profile_do_not_leave_memory_link():
    row = voice(link_memory=False)
    data = people.directory(DID)
    assert len(data["unlinked"]) == 1 and not data["people"]
    pid = people.manage(DID, {"action": "create", "name": "甲"})
    people.manage(DID, dict(action="link", person_id=pid, kind="voice", sample_id=row["id"]))
    people.voice_profile_service.update_voice_profile_name(row["id"], "甲乙", device_id=DID)
    assert people.directory(DID)["people"][0]["name"] == "甲乙"
    people.voice_profile_service.delete_voice_profile(row["id"], device_id=DID)
    assert not memory_store.load(DID).identities


def test_out_of_order_stop_does_not_clear_current_audio():
    from deskbot_server.service.application.realtime_voiceprint import RealtimeVoiceprint

    sampler = RealtimeVoiceprint(DID)
    sampler.begin_turn("now")
    sampler.audio.extend(b"now")
    sampler.finish_turn("old")
    assert sampler.audio == b"now"
