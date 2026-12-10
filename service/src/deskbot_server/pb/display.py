"""表情 LCD 逻辑分辨率（与固件 / pb 下发坐标一致）。"""

from __future__ import annotations

import copy
from typing import Any

FACE_LCD_WIDTH = 284
FACE_LCD_HEIGHT = 240

# 旧单色小屏（设计稿 / 迁移源坐标系）
FACE_LCD_LEGACY_WIDTH = 128
FACE_LCD_LEGACY_HEIGHT = 64

# 等比缩放，避免宽高分别拉伸导致表情变形
_SCALE_UNIFORM = min(FACE_LCD_WIDTH / FACE_LCD_LEGACY_WIDTH, FACE_LCD_HEIGHT / FACE_LCD_LEGACY_HEIGHT)
_OFFSET_X = int(round((FACE_LCD_WIDTH - FACE_LCD_LEGACY_WIDTH * _SCALE_UNIFORM) / 2))
_OFFSET_Y = int(round((FACE_LCD_HEIGHT - FACE_LCD_LEGACY_HEIGHT * _SCALE_UNIFORM) / 2))

_X_KEYS = frozenset({"x", "x0", "x1", "x2"})
_Y_KEYS = frozenset({"y", "y0", "y1", "y2"})
_SIZE_KEYS = frozenset({"w", "h", "r", "radius", "rw", "rh"})


def _scale_legacy_scalar(v: int | float) -> int:
    return int(round(float(v) * _SCALE_UNIFORM))


def _map_legacy_x(v: int | float) -> int:
    return _scale_legacy_scalar(v) + _OFFSET_X


def _map_legacy_y(v: int | float) -> int:
    return _scale_legacy_scalar(v) + _OFFSET_Y


def scale_primitive(prim: dict[str, Any]) -> dict[str, Any]:
    """将 128×64 坐标系下的单图元等比缩放到当前 LCD（居中留边）。"""
    out = copy.deepcopy(prim)
    for k, val in list(out.items()):
        if not isinstance(val, (int, float)):
            continue
        if k in _X_KEYS:
            out[k] = _map_legacy_x(val)
        elif k in _Y_KEYS:
            out[k] = _map_legacy_y(val)
        elif k in _SIZE_KEYS:
            out[k] = _scale_legacy_scalar(val)
    return out


def scale_primitives(prims: list[Any]) -> list[dict[str, Any]]:
    return [scale_primitive(p) for p in prims if isinstance(p, dict) and str(p.get("shape") or "").strip()]
