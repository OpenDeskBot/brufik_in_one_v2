"""Real scheduler, persistence and playback, with simulated upstream audio and ROM."""

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from deskbot_server.model.pb_seq import PbType
from deskbot_server.service import scheduled_task_service as st
from deskbot_server.service.application.external_reminder_scheduler import ExternalReminderScheduler
from tests.test_flecket import audio, client
from tests.test_moss_live import FakeClient, cleanup, pcm, setup, until
from tests.test_robot_performance import acknowledge, live_bridge


@pytest.fixture
def clock(monkeypatch):
    now = [datetime(2026, 12, 13, 9, tzinfo=st.CST)]
    monkeypatch.setattr(st, "cst_now", lambda: now[0])
    return now


def read(item):
    return st.get_scheduled_task(item["id"], device_id=item["device_id"])


def test_absolute_time_and_edit_after_due(clock):
    item = st.create_scheduled_task("robot", "运动", run_at="2028-01-01T17:00:00Z")
    assert item["run_at"] == "2028-01-02 01:00:00"
    assert st.create_scheduled_task("robot", "运动", run_at=item["run_at"])["deduped"]
    for kwargs in (
        dict(task_kind="recurring", delay_minutes=1),
        dict(run_at="2026-12-13 08:59"),
        dict(cron="59 8 13 12 *"),
        dict(cron="1 9 13 12 2028"),
        dict(delay_minutes=1, delay_seconds=2),
    ):
        with pytest.raises(ValueError):
            st.create_scheduled_task("robot", "运动", **kwargs)
    soon = st.create_scheduled_task("robot", "运动", delay_seconds=20)
    clock[0] += timedelta(seconds=23)
    revised = st.update_scheduled_task(soon["id"], device_id="robot", description="运动一下")
    assert revised["run_at"] == soon["run_at"]
    with pytest.raises(ValueError):
        st.update_scheduled_task(soon["id"], device_id="robot", cron="5 9 * * *")
    st.update_scheduled_task(soon["id"], device_id="robot", enabled=False)
    with pytest.raises(ValueError):
        st.update_scheduled_task(soon["id"], device_id="robot", enabled=True)


def test_expired_lease_and_late_receipt(clock):
    item = st.create_scheduled_task("robot", "开会", delay_seconds=1)
    clock[0] += timedelta(seconds=2)
    (first,) = st.claim_due_tasks()
    with pytest.raises(ValueError):
        st.update_scheduled_task(item["id"], device_id="robot", enabled=False)
    with pytest.raises(ValueError):
        st.delete_scheduled_task(item["id"], device_id="robot")
    assert not st.claim_due_tasks()
    clock[0] += timedelta(seconds=91)
    (new,) = st.claim_due_tasks()
    st.finish_scheduled_task(item["id"], ok=True, token=first["lease_token"])
    assert read(item)["status"] == "running"
    for delay in (2, 4, 8, 16, 30, 30):
        st.retry_failed_delivery(item["id"], "离线", token=new["lease_token"], failed=False)
        clock[0] += timedelta(seconds=delay - 1)
        assert not st.claim_due_tasks()
        clock[0] += timedelta(seconds=1)
        (new,) = st.claim_due_tasks()
        assert new["next_run_at"] == item["next_run_at"]
    st.finish_scheduled_task(item["id"], ok=True, token=new["lease_token"])
    assert read(item)["status"] == "completed"


@pytest.mark.parametrize("devices", [1, 10])
def test_offline_backlog_does_not_starve_online_device(clock, devices):
    async def run():
        call = AsyncMock(return_value={"ok": True})
        hub = SimpleNamespace(_devices={"online": SimpleNamespace(conversation_session=SimpleNamespace(announce=call))})
        scheduler = ExternalReminderScheduler(hub)
        for i in range(10):
            st.create_scheduled_task(f"offline-{i % devices}", str(i), delay_seconds=1)
        online = st.create_scheduled_task("online", "在线", delay_seconds=2)
        clock[0] += timedelta(seconds=3)
        for _ in range(2):
            await scheduler.tick()
            await asyncio.gather(*list(scheduler._workers))
            clock[0] += timedelta(seconds=1)
        call.assert_awaited_once()
        assert read(online)["status"] == "completed"

    asyncio.run(run())


async def emit_flecket(c):
    await until(lambda: any(x["type"] == "response.create" for x in c.ws.sent))
    request = next(x["response"] for x in c.ws.sent if x["type"] == "response.create")
    assert "喝水" in request["instructions"] and not request["tools"]
    marker = request["metadata"]
    c.ws.emit("response.created", response={"id": "reminder", "metadata": marker})
    audio(c.ws, rid="reminder", ms=80)
    c.ws.emit("response.output_audio.done", response_id="reminder", item_id="item-reminder")
    c.ws.emit("response.done", response={"id": "reminder", "status": "completed", "metadata": marker})


def test_from_live_tool_to_rom(clock, monkeypatch):
    async def run():
        c, hub, entry, bridge, sent, worker = await live_bridge(monkeypatch)
        scheduler = ExternalReminderScheduler(hub)
        try:
            task = await c.agent_tool_handler(
                "schedule_task",
                dict(action="create", task="喝水", task_kind="once", delay_seconds=1),
                generation=c._input_generation,
                call_id="audit",
                response_id="audit-r",
            )
            assert task["ok"]
            clock[0] += timedelta(seconds=1)
            await scheduler.tick()
            await emit_flecket(c)
            await until(lambda: any(x.type == PbType.END for x, _ in sent))
            assert read(task)["status"] == "running"
            acknowledge(entry, next(x for x, _ in sent if x.type == PbType.END))
            await until(lambda: read(task)["status"] == "completed")
            assert not read(task)["enabled"]
        finally:
            await scheduler.aclose()
            await cleanup(bridge, worker)

    asyncio.run(run())


@pytest.mark.parametrize("provider,enabled", [("moss-live", False), ("moss-live", True), ("flecket", False)])
def test_output_only_preview_preserves_schedule(monkeypatch, provider, enabled):
    async def run():
        hub, entry, original, _, sent, worker = await setup(monkeypatch)
        entry.conversation_provider = provider
        if not enabled:
            entry.conversation_session = None
        entry.link = SimpleNamespace(
            enabled=enabled,
            connected=lambda: True,
            stop=asyncio.Event(),
            claim_code=0,
            reload=False,
            media=SimpleNamespace(task=None, offer_ack=lambda ack: None),
        )
        if provider == "moss-live":
            fake = FakeClient()
            monkeypatch.setattr("deskbot_server.service.moss_live_service.MossLiveClient", lambda cfg: fake)
            monkeypatch.setattr("deskbot_server.service.moss_live_service.moss_config", lambda did: fake.config)
        else:
            fake = client()
            fake.start = AsyncMock()
            monkeypatch.setattr("deskbot_server.client.flecket_live.FlecketLiveClient", lambda cfg: fake)
            monkeypatch.setattr("deskbot_server.service.conversation_service.flecket_config", lambda did: fake.config)
        scheduler = ExternalReminderScheduler(hub)
        item = st.create_scheduled_task("robot", "喝水", delay_minutes=30)
        before = read(item)
        job = asyncio.create_task(scheduler.preview(item))
        try:
            if provider == "flecket":
                await emit_flecket(fake)
            else:
                await until(lambda: bool(fake.sent) or job.done())
                assert fake.sent and "喝水" in fake.sent[0]["response"]["instructions"]
                ctx = {"run_id": "r", "turn_id": "t"}
                fake.emit("audio", {**ctx, "chunk_id": 1}, pcm(80))
                fake.emit("response.audio.done", ctx)
            await until(lambda: any(x.type == PbType.END for x, _ in sent))
            assert not job.done()
            assert not (await scheduler.preview(item))["ok"]
            acknowledge(entry, next(x for x, _ in sent if x.type == PbType.END))
            assert (await asyncio.wait_for(job, 2))["ok"]
            assert read(item) == before
            if provider == "moss-live":
                assert fake.output_only and fake.closed and not fake.uploaded and not fake.cameras
            assert not original._reminder_pending
        finally:
            job.cancel()
            await asyncio.gather(job, return_exceptions=True)
            await cleanup(original, worker)

    asyncio.run(run())
