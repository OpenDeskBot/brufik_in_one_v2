"""Offline smoke test. No application DB, models, network or hardware required."""

import importlib.util
from pathlib import Path
from unittest.mock import patch


def test_auto_enrollment_local():
    module = Path(__file__).resolve().parents[1] / "src/deskbot_server/service/application/auto_enrollment.py"
    spec = importlib.util.spec_from_file_location("auto_local", module)
    a = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(a)
    a._ENABLED = True
    f = {"face_id": 2, "embedding": [1.0] * 512}
    v = [1.0] * 256
    with patch.object(a._worker, "submit") as submit, patch.object(a.time, "monotonic", side_effect=range(500)):
        for _ in range(4):
            a.observe_faces("a", [f])
        a.observe_faces("a", [f, f])
        for _ in range(4):
            a.observe_faces("a", [f])
        assert not submit.called
        a.observe_faces("a", [f])
        assert submit.call_count == 1 and submit.call_args[0][1] == ("a", "face")
        for i in range(6):
            a.observe_faces("b", [dict(f, person_name="已命名")])
            a.observe_voice("a", "same", v, 1.1)
            a.observe_voice("b", str(i), v, 0.2)
        assert submit.call_count == 1
        a.observe_voice("a", "two", v, 1.4)
        a.observe_voice("a", "three", v, 1.4)
        assert submit.call_count == 2 and submit.call_args[0][1] == ("a", "voice")
        a.clear("a")
        assert not a._pending
        for i in range(8):
            a.observe_voice("other", str(i), [(-1.0) ** i] * 256, 2)
        assert submit.call_count == 2
    a._worker.shutdown()


def test_auto_enrollment_persistence(monkeypatch):
    import json
    from deskbot_server.db.transaction import transaction
    from deskbot_server.db.models import Device, User, DeviceProfileFace, DeviceProfileVoice
    from deskbot_server.service.application import auto_enrollment as a
    from deskbot_server.service import face_profile_service, voice_profile_service, people_service

    monkeypatch.setattr(a, "_ENABLED", True)
    with transaction() as tx:
        user = User(email="enroll@example.com", password_hash="dummy")
        tx.add(user)
        tx.flush()
        for did in ("paired", "blocked", "unowned", "cancelled"):
            tx.add(
                Device(
                    device_id=did,
                    owner_user_id=None if did == "unowned" else user.id,
                    conversation_param=json.dumps(
                        {"agent": {"face": did != "blocked", "voiceprint": did != "blocked"}}
                    ),
                )
            )
    face_version, voice_version = face_profile_service.get_version(), voice_profile_service.get_version()
    for did in ("paired", "blocked", "unowned", "cancelled", "paired"):
        a.clear(did)
        for kind in ("face", "voice"):
            ticket = a._pending[(did, kind)] = object()
            if did == "cancelled":
                a.clear(did)
            vector = [1.0] + [0.0] * (511 if kind == "face" else 255)
            a._save((did, kind), vector, 10, ticket)
        a.clear(did)
    with transaction() as tx:
        for model, prefix in ((DeviceProfileFace, "访客-"), (DeviceProfileVoice, "声音-")):
            row = tx.query(model).one()
            assert row.device_id == "paired" and row.name.startswith(prefix)
            assert json.loads(row.descriptor)[0] == 1.0
        assert tx.query(Device).filter_by(device_id="paired").one().servo_mode == "follow"
    assert face_profile_service.get_version() > face_version
    assert voice_profile_service.get_version() > voice_version
    rows = people_service.directory("paired")["people"]
    assert len(rows) == 2
    assert sorted((len(person["face"]), len(person["voice"])) for person in rows) == [(0, 1), (1, 0)]


def test_follow_reverses_horizontal_axis_only(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock
    from types import SimpleNamespace
    from deskbot_server.service.application import camera_servo_follower as follower

    sent = []
    monkeypatch.setattr(follower, "_device_state", {})
    monkeypatch.setattr(follower, "get_auto_reply", lambda did: True)
    monkeypatch.setattr(follower, "get_camera_servo_auto_mode", lambda did: "follow")
    monkeypatch.setattr(follower, "servo_limits", lambda **kw: dict(xMin=0, xMax=180, yMin=0, yMax=180))
    monkeypatch.setattr(follower, "attach_pb_device_hints_from_config", lambda data: None)

    def capture(step, **kw):
        sent.append(step)
        return step

    monkeypatch.setattr(follower, "clamp_servo_step", capture)
    ws = SimpleNamespace(send=AsyncMock(return_value=1))
    for x in (100, 540):
        analysis = dict(image_w=640, image_h=480, landmarks=[dict(name="nose", x=x, y=240)])
        asyncio.run(follower.camera_servo_follower_tick(ws, str(x), analysis))
    assert sent[0]["x"] > 90 > sent[1]["x"]
    assert sent[0]["y"] == sent[1]["y"]
