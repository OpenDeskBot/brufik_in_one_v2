"""Deterministic, read-only prompt background shared by realtime providers."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from functools import cache
from hashlib import blake2s, shake_256
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

_ZONE = ZoneInfo("Asia/Shanghai")
_CONFIG = Path(__file__).resolve().parents[1] / "config" / "behavior.yaml"
logger = logging.getLogger("deskbot-server")


def _texts(values, *, optional=False):
    if not isinstance(values, list) or not 1 <= len(values) <= 500:
        raise ValueError("expected a nonempty list")
    if any(not isinstance(v, str) or len(v) > 64 or (not optional and not v.strip()) for v in values):
        raise ValueError("expected short prompt strings")


def _period(value):
    if type(value) is not int or not 1 <= value <= 10080:
        raise ValueError("invalid period")


@cache
def _rules():
    """Read once, outside the turn path. A bad optional file must not break speech."""
    try:
        config = yaml.safe_load(_CONFIG.read_text(encoding="utf-8"))
        if config["enabled"] is False:
            return None
        if config["enabled"] is not True or not isinstance(config["emotions"], dict):
            raise ValueError("invalid behavior config")
        _texts([config[k] for k in ("guidance", "dialogue", "greeting")])
        for key in ("mood", "energy", "curiosity"):
            curve = config["emotions"][key]
            _period(curve["minutes"])
            _texts(curve["levels"])
            if "rhythm" in curve:
                factors = curve["rhythm"]
                if not isinstance(factors, list) or len(factors) != 24 or any(
                    type(v) not in (int, float) or not 0 <= v <= 1 for v in factors
                ):
                    raise ValueError("invalid hourly rhythm")
        _period(config["activities"]["minutes"])
        _period(config["interests"]["days"])
        _texts(config["activities"]["items"], optional=True)
        _texts(config["interests"]["items"])
        projects = config["projects"]
        _period(projects["days"])
        if not isinstance(projects["items"], list) or not 1 <= len(projects["items"]) <= 500:
            raise ValueError("invalid projects")
        for stages in projects["items"]:
            _texts(stages)
            if len(stages) > projects["days"]:
                raise ValueError("each stage requires at least one day")
        return config
    except (OSError, ValueError, TypeError, KeyError, yaml.YAMLError, RecursionError) as exc:
        logger.warning("动态提示词配置无效，沿用原提示词 %s (%s)", _CONFIG, type(exc).__name__)
        return None


def _blend(a, b, t):
    return a + (b - a) * t * t * (3 - 2 * t)


def _level(seed, name, curve, minute):
    slot, offset = divmod(minute, curve["minutes"])

    def target(index):
        digest = blake2s(f"{name}:{index}".encode(), key=seed, digest_size=4).digest()
        return int.from_bytes(digest, "big") / 2**32

    value = _blend(target(int(slot)), target(int(slot) + 1), offset / curve["minutes"])
    if rhythm := curve.get("rhythm"):
        hour = int(minute // 60) % 24
        value *= _blend(rhythm[hour], rhythm[(hour + 1) % 24], minute % 60 / 60)
    levels = curve["levels"]
    return levels[min(int(value * len(levels)), len(levels) - 1)]


def _pick(seed, name, items, slot):
    """A reproducible permutation per cycle, without storing a cursor or using process hash()."""
    size = len(items)
    cycle, position = divmod(slot, size)

    def shuffle(index):
        keys = shake_256(seed + f"{name}:{index}".encode()).digest(4 * size)
        return sorted(range(size), key=lambda i: keys[4 * i : 4 * i + 4])

    # With two entries, alternating is the only way to avoid adjacent repeats.
    order = shuffle(cycle if size > 2 else 0)
    if size > 2 and cycle and position < 2 and order[0] == shuffle(cycle - 1)[-1]:
        order[0], order[1] = order[1], order[0]
    return items[order[position]]


@dataclass(frozen=True)
class DynamicPrompt:
    activation_day: date
    seed: bytes = field(repr=False)
    rules: dict = field(repr=False, compare=False)

    @classmethod
    def for_device(cls, device_id, activated_at):
        if not device_id or not activated_at or not (rules := _rules()):
            return None
        try:
            stamp = datetime.fromisoformat(activated_at) if isinstance(activated_at, str) else activated_at
            if stamp.tzinfo is None:  # SQLite datetime('now') is UTC.
                stamp = stamp.replace(tzinfo=UTC)
            day = stamp.astimezone(_ZONE).date()
        except (ValueError, AttributeError, OverflowError):
            return None
        return cls(day, blake2s(device_id.encode(), digest_size=16).digest(), rules)

    def render(self, *, now=None, greeting=False):
        local = (now or datetime.now(UTC)).astimezone(_ZONE)
        day = (local.date() - self.activation_day).days
        if day < 0:
            return ""
        minute = day * 1440 + local.hour * 60 + local.minute + local.second / 60
        cfg = self.rules
        feelings = "、".join(
            _level(self.seed, name, cfg["emotions"][name], minute) for name in ("mood", "energy", "curiosity")
        )
        activities, interests, projects = cfg["activities"], cfg["interests"], cfg["projects"]
        activity = _pick(self.seed, "activity", activities["items"], int(minute // activities["minutes"]))
        interest = _pick(self.seed, "interest", interests["items"], day // interests["days"])
        slot, within = divmod(day, projects["days"])
        stages = _pick(self.seed, "project", projects["items"], slot)
        stage = stages[within * len(stages) // projects["days"]]
        tone = cfg["greeting" if greeting else "dialogue"]
        thought = f"此刻想法：{activity}。" if activity else ""
        return f"【可选背景】{cfg['guidance']}\n{feelings}。{thought}近期兴趣：{interest}。长期构想：{stage}。{tone}"
