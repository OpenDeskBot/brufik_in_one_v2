"""File memory contracts; person IDs are independent of display names/biometrics."""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

MEMORY_TZ = ZoneInfo("Asia/Shanghai")
SECTIONS = ("基本信息", "爱好", "偏好", "最近关注", "任务", "项目", "健康", "情绪", "经历")
TRANSIENT_DAYS = {"最近关注": 14, "任务": 30, "项目": 30, "健康": 7, "情绪": 1}
MAX_ENTRY_CHARS = 2000
LINE_SEPARATOR = "\t# "


class MemoryVersionConflict(ValueError):
    """The caller must read the new profile before proposing another revision."""


class MemoryEpochChanged(ValueError):
    """An erase invalidated this session and all its delayed work."""


def now_iso() -> str:
    return datetime.now(MEMORY_TZ).isoformat(timespec="milliseconds")


def clean_text(value: Any, *, maximum: int = MAX_ENTRY_CHARS) -> str:
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= maximum:
        raise ValueError(f"内容需要 1～{maximum} 字")
    return value.strip()


def encode_line(label: str, metadata: dict) -> str:
    # One upstream utterance must never forge another log record/section.
    visible = label.replace("\\", "\\\\").replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t")
    return visible + LINE_SEPARATOR + json.dumps(metadata, ensure_ascii=False, separators=(",", ":")) + "\n"


def decode_line(line: str) -> tuple[str, dict] | None:
    visible, sep, raw = line.rstrip("\n").partition(LINE_SEPARATOR)
    if not sep:
        return None
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("记忆记录格式无效")
    return visible, value


def event_text(visible: str) -> str:
    return visible.replace("\\n", "\n").replace("\\r", "\r").replace("\\t", "\t")


def fact_key(section: str, text: str) -> str | None:
    if section == "基本信息":
        for token, key in (("住在", "residence"), ("叫", "name"), ("名字是", "name"), ("职业是", "occupation")):
            if token in text:
                return key
    if section in {"爱好", "偏好"}:
        stopped = re.search(r"(?:戒掉?|不再喝|不喝)(.+?)了$", text)
        if stopped:
            return "interest:" + stopped[1].removeprefix("喝")
        if "以后给我推荐" in text:
            return "recommendation:" + ("饮品" if re.search(r"茶|咖啡|可乐|果汁|饮料|牛奶", text) else text)
        matched = re.search(r"(?:不喜欢|更喜欢|喜欢|讨厌|爱好是|爱好)(.+)$", text)
        return "interest:" + matched[1].strip(" ，,。").removeprefix("喝") if matched else None
    if section == "情绪":
        return "current_mood"
    return None


def indirect_statement(text: str) -> bool:
    return bool(re.search(r'如果|假如|假设|要是|比如|开玩笑|[他她你]说|别人说|[“"]|转述'
                          r'|我(?:的|家)?(?:妈妈?|爸爸?|姐姐?|妹妹?|哥哥?|弟弟?|朋友|同事|爱人|孩子|女儿|儿子)'
                          r'(?:说|喜欢|爱好|想|住|是|不|平时)', text))
