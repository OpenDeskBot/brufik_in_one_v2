"""JSON 配置文件的读写与解析错误处理。"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger("deskbot-server")


def load_json_file(path: str | Path, *, default: Any = None) -> dict[str, Any] | None:
    """读取 JSON 文件，缺失或损坏返回 default。

    统一错误处理：文件不存在 → default；JSON 解析失败 → 日志警告 + default。
    """
    p = str(path)
    if not os.path.isfile(p):
        return default
    try:
        with open(p, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("[json_store] 读取失败 path=%s: %s", p, exc)
        return default
    return raw if isinstance(raw, dict) else default


def save_json_file(path: str | Path, data: Any) -> None:
    """写入 JSON 文件（自动创建父目录，尾部换行）。"""
    p = str(path)
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
