"""每轮舵机动作/表情决策：独立「决策模型」。

对话模型只输出纯文本口语；动作/表情由这里的小模型单独决定。决策失败（服务未启动、
超时、输出无法解析）时返回空动作，不阻塞对话，也不回落对话模型。
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from deskbot_server.client.llm.runtime import chat_acompletion
from deskbot_server.service.llm_context import (
    build_action_decision_prompt,
    build_action_decision_user_message,
    list_llm_expression_names,
    list_llm_move_ids,
    parse_llm_reply,
)
from deskbot_server.service.llm_routing import resolve_decision_llm_config

logger = logging.getLogger("deskbot-server")

# 3s 上限避免前置门控在故障时把对话卡住
DECISION_TIMEOUT_SECONDS = 3.0
# 每轮最多一个动作 + 一个表情：0.8B 决策器输出多动作时只取第一个，画面更可控
DECISION_MAX_MOVES = 1
DECISION_MAX_ANIMS = 1


def _canonical(value: str, valid: dict[str, str]) -> str | None:
    """按小写匹配白名单，返回配置里的规范 id/name；未知 → None。"""
    key = str(value or "").strip()
    return valid.get(key.lower()) if key else None


def _move_entry(item: Any, valid: dict[str, str]) -> Any | None:
    if isinstance(item, str):
        return _canonical(item, valid)
    if not isinstance(item, dict):
        return None
    move_id = _canonical(str(item.get("move") or ""), valid)
    if not move_id:
        return None
    try:
        ms = int(item.get("ms", 0))
    except (TypeError, ValueError):
        ms = 0
    return {"move": move_id, "ms": ms} if ms > 0 else move_id


def _anim_entry(item: Any, valid: dict[str, str]) -> Any | None:
    if isinstance(item, str):
        return _canonical(item, valid)
    if not isinstance(item, dict):
        return None
    anim_name = _canonical(str(item.get("anim") or ""), valid)
    if not anim_name:
        return None
    try:
        ms = int(item.get("ms", 0))
    except (TypeError, ValueError):
        ms = 0
    return {"anim": anim_name, "ms": ms} if ms > 0 else anim_name


def parse_action_decision(raw: str, *, device_id: str | None = None) -> tuple[list[Any], list[Any]]:
    """解析决策模型输出并按设备白名单过滤（大小写不敏感，最多 1 动作 + 1 表情）。"""
    parsed = parse_llm_reply(raw)
    move_valid = {x.lower(): x for x in list_llm_move_ids(device_id=device_id)}
    anim_valid = {x.lower(): x for x in list_llm_expression_names(device_id=device_id)}

    moves: list[Any] = []
    raw_moves = parsed.get("moves") or []
    if isinstance(raw_moves, dict):
        raw_moves = [raw_moves]
    for item in raw_moves:
        entry = _move_entry(item, move_valid)
        if entry is not None and entry not in moves:
            moves.append(entry)
        if len(moves) >= DECISION_MAX_MOVES:
            break

    anims: list[Any] = []
    raw_anims = parsed.get("anims") or []
    if isinstance(raw_anims, dict):
        raw_anims = [raw_anims]
    for item in raw_anims:
        entry = _anim_entry(item, anim_valid)
        if entry is not None and entry not in anims:
            anims.append(entry)
        if len(anims) >= DECISION_MAX_ANIMS:
            break
    return moves, anims


async def decide_turn_actions(
    device_id: str | None,
    user_text: str,
    reply_text: str | None = None,
    *,
    request_id: str | None = None,
    judge_input: bool = False,
    context: str = "",
) -> dict[str, Any]:
    """调用决策模型，返回 ``{moves, anims, valid, respond, model, raw, ...}``。

    ``judge_input=True``：在对话模型之前判定输入是否正常（valid）与是否需要
    开口（respond），供语音轮做前置门控。
    该协程从不向调用方抛异常：任何失败都退化为空动作 + valid/respond=True
    （不因决策模型故障把对话变哑）。
    """
    t0 = time.monotonic()
    out: dict[str, Any] = {
        "moves": [],
        "anims": [],
        "valid": True,
        "respond": True,
        "valid_prob": None,
        "respond_prob": None,
        "model": "",
        "raw": "",
        "elapsed_ms": 0,
        "error": None,
    }
    did = str(device_id or "").strip()
    if not did:
        out["error"] = "no device"
        return out
    out["confidence"] = {}

    try:
        cfg = resolve_decision_llm_config(did)
        out["model"] = cfg.model
        system_prompt = build_action_decision_prompt(device_id=did, judge_input=judge_input)
        if not system_prompt:
            out["error"] = "no action/expression catalog"
            return out
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": build_action_decision_user_message(user_text, reply_text, context=context)},
        ]
        content, _meta = await asyncio.wait_for(
            chat_acompletion(messages, device_id=did, config=cfg, temperature=0.2, json_mode=True),
            timeout=DECISION_TIMEOUT_SECONDS,
        )
        out["raw"] = str(content or "")
        parsed = parse_llm_reply(out["raw"])
        out["moves"], out["anims"] = parse_action_decision(out["raw"], device_id=did)
        if judge_input:
            out["valid"] = bool(parsed.get("valid", True))
            out["respond"] = bool(parsed.get("respond", True))
        logger.info(
            "[decision] device_id=%s req=%s model=%s valid=%s respond=%s moves=%s anims=%s raw=%r",
            did,
            request_id,
            out["model"],
            out["valid"],
            out["respond"],
            out["moves"],
            out["anims"],
            out["raw"][:200],
        )
    except TimeoutError:
        out["error"] = f"timeout({DECISION_TIMEOUT_SECONDS:.0f}s)"
        logger.warning("[decision] 决策模型超时，本轮跳过动作/表情 device_id=%s req=%s", did, request_id)
    except Exception as exc:  # 服务未启动 / 云端缺配置 / 输出异常等一律降级
        out["error"] = f"{type(exc).__name__}: {exc}"
        logger.warning(
            "[decision] 决策模型调用失败，本轮跳过动作/表情 device_id=%s req=%s err=%s", did, request_id, exc
        )
    finally:
        out["elapsed_ms"] = int((time.monotonic() - t0) * 1000)
    return out


__all__ = ["DECISION_TIMEOUT_SECONDS", "decide_turn_actions", "parse_action_decision"]
