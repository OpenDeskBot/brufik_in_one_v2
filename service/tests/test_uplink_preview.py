from __future__ import annotations

import asyncio
import datetime
from types import SimpleNamespace

import pytest

def test_confirmed_interruption_retains_raw_followup_instead_of_processed_echo():
    from deskbot_server.service.pipeline.audio import ConnectionSession
    class Vad:
        speech_starts = 0
        def __init__(self): self.seen = []
        def reset(self): self.seen.clear()
        def feed_pcm(self, pcm):
            self.seen.append(pcm)
            return pcm if len(self.seen) >= 2 else None
    async def run():
        session = ConnectionSession.__new__(ConnectionSession)
        session.lock = asyncio.Lock()
        session._vad = Vad()
        session.rom_sr, session.rom_ch, session.rom_codec = 16000, 1, 'pcm16'
        session._raw_barge_until = 0
        session._uplink_open = True
        session._pcm_buffer = bytearray()
        session._decode = lambda payload, *a, **kw: payload
        session.audio_cfg = SimpleNamespace(input_codec='pcm16')
        await session.begin_raw_barge(b'\x10\0' * 4000, 8000)
        raw_question = b'\x20\0' * 320
        utterance, _, _ = await session.feed_audio(b'\x70\0' * 640, 'pcm16', raw_preview=raw_question)
        assert utterance == b'\x20\0' * 640
        assert session._raw_barge_until > 0  # a short stop-only fragment must not discard the question
        session.end_raw_barge()  # final ASR accepted the new question
        assert session._raw_barge_until == 0
    asyncio.run(run())


def test_clock_query_streams_current_time_without_calling_model(monkeypatch):
    from deskbot_server.service import llm_routing
    from deskbot_server.service.application import chat_flow, local_clock_reply
    monkeypatch.setattr(llm_routing, 'resolve_device_llm_provider', lambda _: 'realtime')
    original = local_clock_reply.local_clock_reply
    monkeypatch.setattr(local_clock_reply, 'local_clock_reply', lambda text: original(text, now=datetime.datetime(2026, 11, 10, 14, 59)))
    class Chat:
        async def llm_tool_round(self, *a, **kw):
            raise AssertionError('clock must not wait on a model')
    async def run():
        spoken = []
        async def delta(text): spoken.append(text)
        async def end(): return True
        result = await chat_flow.complete_llm_with_tool_loop(Chat(), '现在几点了？', device_id='robot',
                  pipeline_source='asr', on_delta=delta, on_round_end=end)
        assert spoken == ['现在是14点59分。']
        assert result.reply_streamed and result.llm_calls[0]['model'] == 'local_clock'
    asyncio.run(run())


@pytest.mark.parametrize('text', ['明天几点提醒我', '现在几点开门', '你为什么总问几点了'])
def test_other_time_related_requests_keep_model_and_tools(text):
    from deskbot_server.service.application.local_clock_reply import local_clock_reply
    assert local_clock_reply(text) is None


@pytest.mark.parametrize(("heard", "interrupt"), [
    ("猫去森林找星星，停一下，现在几点？", True),
    ("停一下。", True),
    ("能给我讲一个笑话吗？", False),
    ("讲笑话。", False),
    ("今天有点累。", False),
    ("明天我们去逛街吧。", False),
])
def test_realtime_turn_keeps_transcript_without_camera(heard, interrupt):
    from tests.test_flecket import audio, client

    async def run():
        value = client(camera=True)
        ws = value.ws
        try:
            if interrupt:
                audio(ws, rid="previous")
                assert (await value.receive()).audio
            ws.emit("input_audio_buffer.speech_started", item_id="question")
            if interrupt:
                stopped = await value.receive()
                assert stopped.action == "response.interrupted"
                assert stopped.data["run_id"] == "previous"
            start = await value.receive()
            assert start.action == "input.speech.started"
            ws.emit("input_audio_buffer.speech_stopped", item_id="question")
            ws.emit("conversation.item.input_audio_transcription.completed", item_id="question", transcript=heard)
            event = await asyncio.wait_for(value.receive(), 1)
            assert event.action == "input.transcript.done"
            assert event.data["turn_id"] == start.data["turn_id"]
            assert event.data["text"] == heard
        finally:
            await value.close()

    asyncio.run(run())
