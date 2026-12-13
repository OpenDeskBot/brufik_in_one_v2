"""chat_flow 行为（社交轮静默退出 / last_talk 打点）用 FakeChat 直驱 run_chat_turn。
"""

from __future__ import annotations

import asyncio
import json
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest


class FakeHub:
    def __init__(self) -> None:
        self._ts: dict[str, float] = {}

    def note_convo(self, device_id: str) -> None:
        if device_id:
            self._ts[str(device_id)] = time.time()

    def last_convo_ts(self, device_id: str) -> float:
        return self._ts.get(str(device_id or "").strip(), 0.0)

    def set_convo_ts(self, device_id: str, ts: float) -> None:
        self._ts[str(device_id)] = ts


# ---------------------------------------------------------------------------
# run_chat_turn：社交轮静默兜底 + last_talk 打点
# ---------------------------------------------------------------------------


@pytest.fixture()
def temp_env(monkeypatch, tmp_path):
    """临时 data 目录 + 临时数据库（run_chat_turn 会话链）。"""
    from deskbot_server.service import device_data_paths as dd

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(dd, "DATA_DIR", data_dir)
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("DESKBOT_DB_PATH", str(Path(tmp) / "test.db"))
        from deskbot_server.db import init_database
        from deskbot_server.db.engine import init_engine, reset_engine

        reset_engine()
        init_engine(Path(tmp) / "test.db")
        init_database()
        yield data_dir
        reset_engine()


class _FakeChat:
    """直驱 run_chat_turn 的最小 Chat：单轮返回固定 JSON envelope（不做 TTS/pb）。

    run_chat_turn 恒走原生 function calling（llm_tool_round，无工具调用即 content=最终 envelope）。
    """

    def __init__(self, llm_json: str) -> None:
        self.llm_json = llm_json
        self.tts_calls = 0
        self.settings = SimpleNamespace()

    async def llm_tool_round(self, text, **kw):
        from deskbot_server.service.llm_service import LlmToolRoundResult

        return LlmToolRoundResult(content=self.llm_json, tool_calls=[], meta={})


def _run_turn(monkeypatch, chat, user_text, *, device_id="dev_chat", known_users=("小明",)):
    """以文本轮驱动 run_chat_turn（免语音装配），返回 (result, downlink)。

    need_reply=true 的口播链以 no-op 顶替（行为判定在 LLM 结果层，不跑真 TTS/pb）。
    """
    import deskbot_server.service.application.chat_flow as cf

    monkeypatch.setattr(cf, "recognized_known_users", lambda dev: list(known_users))

    class _DL:
        def __init__(self) -> None:
            self.stages: list[str] = []

        async def emit_stage(self, stage, **kw):
            self.stages.append(stage)

    dl = _DL()

    async def _fake_playback(chat_, **kw):
        return None

    monkeypatch.setattr(cf, "_run_pb_playback", _fake_playback)

    async def _go():
        return await cf._run_chat_turn_unarbitrated(dl, chat, user_text, device_id=device_id, force_voice=True)

    return asyncio.run(_go()), dl


def test_social_round_meta_report_silenced(temp_env, monkeypatch):
    """社交轮 LLM 输出 meta 汇报语 → 兜底静默（不口播）。"""
    chat = _FakeChat(json.dumps({"need_reply": True, "tts": "已向小明问好", }, ensure_ascii=False))
    result, dl = _run_turn(monkeypatch, chat, "[系统主动问候] 检测到认识的人（小明）在面前")
    assert result.need_reply is False  # meta 文案不照字朗读
    assert "tts_start" not in dl.stages


def test_social_round_real_greeting_kept(temp_env, monkeypatch):
    """社交轮正常问候语 → need_reply 保持 true（真实口播路径需真 TTS，此处只验判定）。"""
    chat = _FakeChat(json.dumps({"need_reply": True, "tts": "小明，早上好呀！", }, ensure_ascii=False))
    result, _dl = _run_turn(monkeypatch, chat, "[系统主动问候] 检测到认识的人（小明）在面前")
    assert result.need_reply is True
    assert result.llm_text == "小明，早上好呀！"


def test_user_round_stamps_last_talk(temp_env, monkeypatch):
    """用户发起轮识别出已知用户 → 成功后自动打点 last_talk。"""
    chat = _FakeChat(json.dumps({"need_reply": False, "tts": "", }, ensure_ascii=False))
    result, _dl = _run_turn(monkeypatch, chat, "早上好呀", known_users=("小明",))
    assert result.status == "ok"
    p = temp_env / "dev_chat" / "user_last_talk_小明.txt"
    assert p.is_file()
    first = p.read_text(encoding="utf-8").splitlines()[0]
    assert first[:4].isdigit() and len(first) == 19  # "YYYY-MM-DD HH:MM:SS"


def test_system_rounds_do_not_stamp(temp_env, monkeypatch):
    """定时和主动问候轮都不打点 last_talk。"""
    from deskbot_server.service.application import chat_flow as cf

    for prefix in ("[系统定时任务]", "[系统主动问候]"):
        chat = _FakeChat(json.dumps({"need_reply": False, "tts": "", }, ensure_ascii=False))
        _run_turn(monkeypatch, chat, f"{prefix} 试试", known_users=("小明",))
        assert not (temp_env / "dev_chat" / "user_last_talk_小明.txt").exists(), prefix
