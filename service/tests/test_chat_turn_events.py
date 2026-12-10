"""对话流水事件字段。"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest


@pytest.fixture()
def temp_db(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "test.db"
        monkeypatch.setenv("DESKBOT_DB_PATH", str(db_path))
        from deskbot_server.db import init_database
        from deskbot_server.db.engine import init_engine, reset_engine

        reset_engine()
        init_engine(db_path)
        init_database()
        yield db_path


def test_extract_face_sight_lines_from_assembled_message():
    """气泡展示的识别文本应从装配好的 user 消息中提取（与 prompt 同源）。"""
    from deskbot_server.service.application.chat_flow import _extract_face_sight_lines

    message = (
        "[图像识别:\n"
        "   faceid=2, 人脸置信度=0.91, name=妈妈, 人物识别置信度=0.72\n"
        "   faceid=3, 人脸置信度=0.80, name=未知, 人物识别置信度=0.10\n"
        "]\n"
        "\n"
        "用户正文: 你好"
    )
    sight = _extract_face_sight_lines(message)
    assert sight is not None and "faceid=2" in sight and "faceid=3" in sight
    assert "用户正文" not in sight
    # 无 faceid 行（未识别到人脸）→ None
    no_faces = "[图像识别:\n   (未检测到人脸)\n]\n\n用户正文: 你好"
    assert _extract_face_sight_lines(no_faces) is None
    assert _extract_face_sight_lines("") is None


class _RecEvents:
    def __init__(self) -> None:
        self.turns: list[dict] = []
        self.touched: list[tuple[str, str]] = []

    async def publish_turn(self, event: dict) -> None:
        self.turns.append(event)

    async def touch_device(self, device_id: str, status: str) -> None:
        self.touched.append((device_id, status))


def test_publish_chat_turn_carries_new_fields(temp_db):

    from deskbot_server.model.chat import ChatTurnResult
    from deskbot_server.service.application.chat_flow import publish_chat_turn
    turn = ChatTurnResult(
        llm_text="你好呀",
        llm_calls=[
            {"n": 1, "model": "qwen3.8-2b", "ms": 1200, "text": '{"tts":"你好"}', "truncated": False},
            {"n": 2, "model": "qwen3.8-2b", "ms": 800, "text": '{"tts":"你好呀"}', "truncated": False},
        ],
        system_prompt="你是小歪，桌面机器人。\n[附录] 可用动作表情……",
        face_sight="图像识别:\n  faceid=2, 人脸置信度=0.91, name=妈妈, 人物识别置信度=0.72",
        t_llm_end=1.0,
        t_tts_synth_end=1.4,
        t_tts_end=2.0,
    )
    rec = _RecEvents()

    async def _run():
        await publish_chat_turn(
            rec,
            "deskbot_audio",
            source="asr",
            asr_text="你好",
            t_asr_start=0.0,
            t_asr_text=0.2,
            turn=turn,
            request_id="req_1",
        )

    import asyncio

    asyncio.run(_run())
    evt = rec.turns[0]
    assert len(evt["llm_calls"]) == 2
    assert evt["llm_calls"][0]["model"] == "qwen3.8-2b"
    assert evt["llm_model"] == "qwen3.8-2b"
    assert evt["asr_ms"] == 200
    assert evt["tts_ms"] == 400
    # 人脸画面与识别文本 / system prompt 透传
    assert evt["face_sight"] == turn.face_sight
    assert evt["system_prompt"] == turn.system_prompt
    # 标签在已初始化 DB 下可按设备解析（未注册设备回落默认 provider）
    assert evt["asr_model"] == "funasr · SenseVoiceSmall"
    assert evt["tts_model"] == "moss-tts-nano · demo-1"
    assert rec.touched == [("deskbot_audio", "ok")]


def test_publish_chat_turn_text_source(temp_db):
    """文本输入没有 ASR 模型。"""
    from deskbot_server.model.chat import ChatTurnResult
    from deskbot_server.service.application.chat_flow import publish_chat_turn

    turn = ChatTurnResult(llm_text="文本问答回复", t_llm_end=1.0, t_tts_synth_end=1.3, t_tts_end=2.0)
    rec = _RecEvents()

    async def _run():
        await publish_chat_turn(
            rec,
            "deskbot_audio",
            source="text",
            asr_text="文本问题",
            t_asr_start=None,
            t_asr_text=0.2,
            turn=turn,
            request_id="req_2",
        )

    import asyncio

    asyncio.run(_run())
    evt = rec.turns[0]
    assert evt["llm_calls"] == []
    assert evt["llm_model"] is None
    assert evt["face_sight"] is None  # text/scheduled 轮无视觉
    assert evt["system_prompt"] is None
    assert evt["asr_model"] is None  # source=text 不解析 asr
    assert evt["tts_model"] == "moss-tts-nano · demo-1"
