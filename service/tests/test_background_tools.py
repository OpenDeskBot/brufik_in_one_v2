"""Exercise the live Flecket path without any physical commands or external accounts."""

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from deskbot_server.model.pb_seq import PbType
from deskbot_server.model.system_event import SystemEvent
from deskbot_server.service import miot_tools
from deskbot_server.service.agent_perception import AgentPerception
from tests.test_flecket import audio
from tests.test_moss_live import cleanup, until
from tests.test_robot_performance import acknowledge, live_bridge, outputs, tool_response


def call(args, name="rom_volume", cid="volume"):
    response = tool_response(args, call_id=cid, rid="tool-" + cid)
    response["output"][0]["name"] = name
    return response


def prompts(c):
    return [x["response"] for x in c.ws.sent if x["type"] == "response.create"]


async def execute(c, tool, **args):
    return await c.agent_tool_handler(tool, args, generation=c._input_generation, call_id="c", response_id="r")


def test_failure_speaks_once_only_after_turn_and_ack(monkeypatch):
    async def run():
        c, _, entry, b, sent, w = await live_bridge(monkeypatch)
        gate = asyncio.Event()

        async def command(*args):
            await gate.wait()
            return {"ok": False, "error": "SECRET SDK error", "status": "timeout"}

        monkeypatch.setattr(b, "rom_command", command)
        try:
            response = call({"action": "set", "value": 40})
            c.ws.emit("response.done", response=response)
            c.ws.emit("response.done", response=response)
            await until(lambda: bool(prompts(c)))
            assert len(outputs(c.ws)) == 1 and outputs(c.ws)[0]["status"] == "accepted"
            await until(lambda: not c._tool_tasks)
            assert b.background.workers
            gate.set()
            await until(lambda: bool(b.background.events))
            assert len(prompts(c)) == 1 and not c.idle()
            c.ws.emit("response.created", response={"id": "normal"})
            await until(lambda: "normal" in c._active_responses)
            assert len(prompts(c)) == 1
            c.ws.emit("response.done", response={"id": "normal", "status": "completed"})
            await until(lambda: len(prompts(c)) == 2)
            announcement = prompts(c)[1]
            assert announcement["tools"] == [] and announcement["tool_choice"] == "none"
            assert '"event":"tool_failed"' in announcement["instructions"]
            assert '"status":"timeout"' in announcement["instructions"]
            assert "SECRET" not in announcement["instructions"]
            metadata = announcement["metadata"]
            c.ws.emit("response.created", response={"id": "followup", "metadata": metadata})
            audio(c.ws, rid="followup", ms=80)
            c.ws.emit("response.output_audio.done", response_id="followup", item_id="item-followup")
            c.ws.emit("response.done", response={"id": "followup", "status": "completed", "metadata": metadata})
            await until(lambda: any(x.type == PbType.END for x, _ in sent))
            assert b._announcements
            acknowledge(entry, next(x for x, _ in sent if x.type == PbType.END))
            await until(lambda: not b._announcements)
            assert len(prompts(c)) == 2 and not b.background.events
        finally:
            await cleanup(b, w)

    asyncio.run(run())


@pytest.mark.parametrize("action", ["get", "set"])
def test_next_voice_turn_does_not_wait_for_previous_tool(monkeypatch, action):
    async def run():
        c, _, _, b, _, w = await live_bridge(monkeypatch)
        gate = asyncio.Event()
        started = asyncio.Event()

        async def command(*args):
            started.set()
            await gate.wait()
            return {"ok": True, "status": "completed", "volume": 30}

        monkeypatch.setattr(b, "rom_command", command)
        c.memory_context_provider = None
        c.system_event_provider = AsyncMock(
            return_value=SystemEvent.create("perception_snapshot", "sample", "perception", {})
        )
        try:
            c.ws.emit("response.done", response=call({"action": action, "value": 30}))
            await until(started.is_set)
            if action == "set":
                await until(lambda: bool(prompts(c)))
                assert outputs(c.ws)[0]["status"] == "accepted"
            else:
                assert not outputs(c.ws)
            c.ws.emit("input_audio_buffer.speech_started", item_id="n")
            c.ws.emit("input_audio_buffer.speech_stopped", item_id="n")
            c.ws.emit("input_audio_buffer.committed", item_id="n")
            await until(lambda: any(x.get("metadata", {}).get("deskbot_turn") for x in prompts(c)))
            n = len(prompts(c))
            gate.set()
            await until(lambda: not c._tool_tasks and not b.background.workers)
            assert len(prompts(c)) == n and not b.background.events
        finally:
            await cleanup(b, w)

    asyncio.run(run())


def test_ordered_volume_overwrite_quiet_and_backpressure(monkeypatch):
    async def run():
        c, _, _, b, _, w = await live_bridge(monkeypatch)
        gate = asyncio.Event()
        values = []

        async def command(op, args):
            values.append(args["value"])
            await gate.wait()
            return {"ok": False}

        monkeypatch.setattr(b, "rom_command", command)
        try:
            assert not (await execute(c, "rom_volume", action="set", value=110))["ok"]
            for n in (30, 50, 80):
                assert (await execute(c, "rom_volume", action="set", value=n, speak=False))["status"] == "accepted"
            await until(lambda: bool(values))
            assert values == [80]
            gate.set()
            await until(lambda: not b.background.workers)
            assert not b.background.events and not prompts(c)
            gate.clear()
            for _ in range(12):
                assert (await execute(c, "rom_volume", action="adjust", value=1, speak=False))["status"] == "accepted"
            assert (await execute(c, "rom_volume", action="adjust", value=1))["status"] == "busy"
        finally:
            await cleanup(b, w)
        assert not b.background.workers

    asyncio.run(run())


def test_identity_dependencies_and_expiry(monkeypatch):
    async def run():
        c, _, _, b, _, w = await live_bridge(monkeypatch)
        result = {"ok": True, "status": "registered", "person_id": "private-id", "name": "private-name"}
        monkeypatch.setattr(AgentPerception, "execute", AsyncMock(return_value=result))
        b.memory.attribute_enrollment = AsyncMock()
        try:
            voice = await execute(c, "register_voiceprint", name="小明", wait_for_result=True)
            assert voice["person_id"] == "private-id"
            c._speech_active = True
            face = await execute(c, "register_face", name="小明", person_id=voice["person_id"])
            assert face["status"] == "accepted"
            await until(lambda: bool(b.background.events))
            _, event = b.background.events[0]
            assert event.event == "tool_completed" and "private-" not in event.context()
            b.background.events[0] = (None, replace(event, expires_at=datetime.now(UTC) - timedelta(seconds=1)))
            c._speech_active = False
            await until(lambda: not b.background.events)
            assert not prompts(c)
        finally:
            await cleanup(b, w)

    asyncio.run(run())


def test_miot_async_query_redaction_and_real_sync_lookup(monkeypatch):
    async def run():
        c, _, _, b, _, w = await live_bridge(monkeypatch)

        def mock(args, *, device_id):
            assert device_id == "robot"
            return {
                "ok": True,
                "secret": "private",
                "properties": [{"key": "temperature", "value": 23, "did": "private"}],
            }

        monkeypatch.setattr(miot_tools, "execute_miot_tool", mock)
        try:
            assert not (await execute(c, "miot", action="set", key="on", name="灯", value=True))["ok"]
            b.agent_tools.preferences = replace(b.agent_tools.preferences, miot=True)
            result = await execute(c, "miot", action="props", key="temperature", did="device")
            assert result["properties"][0]["value"] == 23
            c._speech_active = True
            assert (await execute(c, "miot", action="set", key="on", name="灯", value=False))["status"] == "accepted"
            assert (await execute(c, "miot", action="props", key="temperature", did="device", background=True))[
                "status"
            ] == "accepted"
            await until(lambda: not b.background.workers)
            assert len(b.background.events) == 1
            _, event = b.background.events[0]
            assert event.event == "tool_completed" and "private" not in event.context()
            assert json.loads(event.context())["data"]["properties"] == [{"key": "temperature", "value": "23"}]
            assert not prompts(c)
        finally:
            await cleanup(b, w)

    asyncio.run(run())


def test_volume_read_is_ordered_with_prior_write(monkeypatch):
    async def run():
        c, _, _, b, _, w = await live_bridge(monkeypatch)
        gate = asyncio.Event()
        calls = []

        async def command(op, args):
            calls.append(args["action"])
            if args["action"] == "set":
                await gate.wait()
            return {"ok": True, "status": "completed", "volume": 80}

        monkeypatch.setattr(b, "rom_command", command)
        try:
            await execute(c, "rom_volume", action="set", value=80)
            read = asyncio.create_task(execute(c, "rom_volume", action="get"))
            await until(lambda: calls == ["set"])
            assert not read.done()
            gate.set()
            assert (await read)["volume"] == 80
            assert calls == ["set", "get"]
        finally:
            await cleanup(b, w)

    asyncio.run(run())


def test_timeout_and_disconnect_discard_notification(monkeypatch):
    async def run():
        c, _, entry, b, _, w = await live_bridge(monkeypatch)
        gate = asyncio.Event()
        b.background.timeout = 0.05
        c._speech_active = True
        try:
            b.background.submit("rom_volume", gate.wait, speak=True, action="set", lane="volume")
            await until(lambda: bool(b.background.events))
            assert b.background.events[0][1].as_dict()["data"]["status"] == "timeout"
            entry.generation += 1
            c._speech_active = False
            await until(b.background.dispatcher.done)
            assert not prompts(c)
            assert not b.background.submit("rom_volume", gate.wait, speak=True)["ok"]
        finally:
            await cleanup(b, w)

    asyncio.run(run())
