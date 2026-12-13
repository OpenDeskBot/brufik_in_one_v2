import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine

from deskbot_server.client.flecket_live import FlecketLiveClient
from deskbot_server.client.moss_live import MossLiveClient
from deskbot_server.dao import device_mapper, user_mapper
from deskbot_server.dao.conversation_mapper import get_conversation, set_conversation
from deskbot_server.db.init_db import _migrate_devices_schema
from deskbot_server.model import dynamic_prompt as dp
from deskbot_server.model.dynamic_prompt import DynamicPrompt
from deskbot_server.model.system_event import SystemEvent
from deskbot_server.service import conversation_service as service
from deskbot_server.service.device_identity_service import ensure_device_identity
from deskbot_server.service.device_transfer import release

START = datetime(2026, 11, 30, 16, tzinfo=UTC)  # 12/1 midnight in Shanghai


def test_local_day_restart_and_continuous_schedule():
    first = DynamicPrompt.for_device("one", "2026-11-30 16:00:01")
    second = DynamicPrompt.for_device("one", "2026-12-01T23:59:59+08:00")
    assert first.activation_day == second.activation_day == date(2026, 12, 1)
    assert not first.render(now=START - timedelta(seconds=1))
    shifted = DynamicPrompt.for_device("one", START + timedelta(days=42))
    other = DynamicPrompt.for_device("two", START)
    times = [START + timedelta(minutes=i * 50) for i in range(20)]
    schedule = [first.render(now=t) for t in times]
    assert schedule == [second.render(now=t) for t in times]
    assert schedule == [shifted.render(now=t + timedelta(days=42)) for t in times]
    assert schedule != [other.render(now=t) for t in times]
    assert len(set(schedule)) >= 18
    assert "小歪" not in dp._CONFIG.read_text(encoding="utf-8")
    assert first.render(now=START) == first.render(now=START + timedelta(seconds=1))
    assert dp._blend(0, 1, 0.5) == 0.5
    assert dp._blend(0, 1, 0.999) > 0.99999


def test_stage_boundaries_are_calendar_days_and_themes_cover_a_full_cycle():
    prompt = DynamicPrompt.for_device("one", START)
    projects = prompt.rules["projects"]
    stages = []
    for i in range(len(projects["items"])):
        project = dp._pick(prompt.seed, "project", projects["items"], i)
        stages.append(project)
        for j, text in enumerate(project):
            boundary = START + timedelta(days=28 * i + 7 * j)
            assert text in prompt.render(now=boundary)
            assert text in prompt.render(now=boundary + timedelta(days=7, seconds=-1))
    assert sorted(stages) == sorted(projects["items"])


def test_offline_registration_does_not_activate_and_transfer_does_not_restart():
    ensure_device_identity("robot")
    assert service.flecket_config("robot").dynamic_prompt is None
    assert service.conversation_provider("robot") == "flecket"
    assert not get_conversation("robot")["activated_at"]
    assert service.connected_provider("robot") == "flecket"
    stamp = get_conversation("robot")["activated_at"]
    assert stamp and not device_mapper.get_by_device_id("robot").owner_user_id
    assert service.moss_config("robot").dynamic_prompt == service.flecket_config("robot").dynamic_prompt
    assert service.moss_config("robot").dynamic_prompt.render()
    assert device_mapper.mark_activated("robot") == 0
    user_mapper.create("u", "user@example.org", "unused", False)
    device_mapper.claim("robot", "u", "test")
    assert release("robot", owner="u")
    service.connected_provider("robot")
    assert get_conversation("robot")["activated_at"] == stamp


def test_legacy_activation_uses_evidence_not_creation_or_later_ownership():
    engine = create_engine("sqlite://")
    with engine.begin() as db:
        db.exec_driver_sql("CREATE TABLE devices (device_id TEXT, created_at TEXT, claimed_at TEXT, last_seen_at TEXT)")
        db.exec_driver_sql("""INSERT INTO devices VALUES
            ('new','2020-01-01',NULL,NULL),
            ('known','2020-01-01','2026-11-10','2026-10-31'),
            ('old','2020-01-01','2026-10-05',NULL)""")
    _migrate_devices_schema(engine)
    with engine.begin() as db:
        db.exec_driver_sql("UPDATE devices SET claimed_at='2026-12-18'")
    _migrate_devices_schema(engine)
    with engine.connect() as db:
        dates = dict(db.exec_driver_sql("SELECT device_id, date(activated_at) FROM devices").all())
        assert dates == {"new": None, "known": "2026-10-31", "old": "2026-10-05"}


@pytest.mark.parametrize("content", ["enabled: false", "enabled: true", "foo: [", "null"])
def test_invalid_or_disabled_configuration_is_optional(tmp_path, monkeypatch, content):
    path = tmp_path / "behavior.yaml"
    path.write_text(content)
    monkeypatch.setattr(dp, "_CONFIG", path)
    dp._rules.cache_clear()
    try:
        assert DynamicPrompt.for_device("one", START) is None
    finally:
        dp._rules.cache_clear()


def test_unbound_custom_prompts_survive_both_providers_no_memory_or_extra_roundtrips(monkeypatch):
    ensure_device_identity("free")
    persona = "你是阿蓝。\n\n说话沉稳。"
    greeting = "见面时只说你好。"
    params = json.dumps({"agent": {"persona": persona, "face_greeting_prompt": greeting, "memory": False}})
    set_conversation("free", "flecket", params)
    service.connected_provider("free")
    moss = MossLiveClient(service.moss_config("free"))
    flecket = FlecketLiveClient(service.flecket_config("free"))
    flecket._session_instructions = persona
    flecket.ws = AsyncMock()
    moss.send = AsyncMock()
    rules = flecket.config.dynamic_prompt.rules
    monkeypatch.setattr(dp, "_rules", lambda: pytest.fail("unexpected config read during turn"))
    monkeypatch.setattr(service, "get_conversation", lambda _: pytest.fail("unexpected DB read during turn"))

    event = SystemEvent.create("perception_snapshot", "speaking", "perception", {})
    for text in (flecket._event_instructions(event), moss._instructions("private-sample-only")):
        assert text.startswith(persona)
        assert text.count("【可选背景】") == 1 and rules["dialogue"] in text
        assert "private-sample-only" not in text and "小歪" not in text
    for client in (moss, flecket):
        assert asyncio.run(client.send_face_greeting(client.config.agent.face_greeting_prompt))
    moss.send.assert_awaited_once()
    flecket.ws.send.assert_awaited_once()
    for data in (moss.send.await_args.args[0], json.loads(flecket.ws.send.await_args.args[0])):
        text = data["response"]["instructions"]
        assert persona in text and greeting in text and rules["greeting"] in text
        assert rules["dialogue"] not in text and "小歪" not in text
    reminder = SystemEvent.create("reminder_due", "due", "scheduler", {"content": "开会"})
    assert "【可选背景】" not in flecket._event_instructions(reminder)
    original = flecket._event_instructions(event)
    flecket._session_instructions += "a" * (16001 - len(original))
    limited = flecket._event_instructions(event)
    assert "【可选背景】" not in limited and len(limited) <= 16000
    assert get_conversation("free")["conversation_param"] == params


@pytest.mark.parametrize("size", [1, 2, 3, 12, 20])
def test_no_adjacent_repeat_across_cycles(size):
    items = list(range(size))
    sequence = [dp._pick(b"test", "project", items, i) for i in range(25 * size)]
    for i in range(0, len(sequence), size):
        assert sorted(sequence[i : i + size]) == items
    if size > 1:
        assert all(a != b for a, b in zip(sequence, sequence[1:], strict=False))


def test_shipped_persona_and_greeting_fit_dynamic_background():
    from deskbot_server.model.realtime import DEFAULT_FACE_GREETING_PROMPT, DEFAULT_PERSONA
    from deskbot_server.service.device_data_paths import load_llm_system_prompt

    # Realtime reads only the first paragraph. Check the on-disk default as well as the fallback.
    assert load_llm_system_prompt().partition("\n\n")[0] == DEFAULT_PERSONA
    assert "小歪" not in DEFAULT_FACE_GREETING_PROMPT
    ensure_device_identity("defaults")
    service.connected_provider("defaults")
    for configure in (service.flecket_config, service.moss_config):
        cfg = configure("defaults")
        assert cfg.agent.persona == DEFAULT_PERSONA
        assert cfg.agent.face_greeting_prompt == DEFAULT_FACE_GREETING_PROMPT
        assert "长期构想" in cfg.dynamic_prompt.render()
        assert "长期构想" in cfg.dynamic_prompt.render(greeting=True)
    set_conversation("defaults", "flecket", json.dumps({"agent": {"persona": "你是阿蓝。"}}))
    for configure in (service.flecket_config, service.moss_config):
        cfg = configure("defaults")
        assert cfg.agent.persona == "你是阿蓝。"
        assert cfg.agent.face_greeting_prompt == DEFAULT_FACE_GREETING_PROMPT
