"""Conservative per-device enrollment from already computed embeddings."""

import logging
import math
import os
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor

_log = logging.getLogger("deskbot-server")
_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="auto-enroll")
_lock = threading.Lock()
_slots = {}
_pending = {}
_cooldown = {}
_PREFIX = {"face": "访客-", "voice": "声音-"}
_ENABLED = os.getenv("DESKBOT_AUTO_ENROLL", "1").strip().lower() not in {"0", "false", "no", "off"}


def clear(device_id):
    with _lock:
        for kind in _PREFIX:
            key = (str(device_id), kind)
            for bucket in (_slots, _pending, _cooldown):
                bucket.pop(key, None)


def _unit(values):
    if not isinstance(values, (list, tuple)) or not 64 <= len(values) <= 2048:
        return None
    vector = tuple(float(n) for n in values)
    norm = math.hypot(*vector)
    if norm < 1e-8 or not math.isfinite(norm):
        return None
    return tuple(n / norm for n in vector)


def _score(a, b):
    if not a or not b or len(a) != len(b):
        return -1
    return sum(x * y for x, y in zip(a, b, strict=True))


def _discard(key):
    with _lock:
        _slots.pop(key, None)


def observe_faces(device_id, faces):
    if not _ENABLED or not device_id:
        return
    key = (str(device_id), "face")
    try:
        f = faces[0] if faces and len(faces) == 1 else {}
        track = f.get("face_id")
        quality = float(f.get("det_score", f.get("confidence", 1)))
        if (
            track is None
            or f.get("person_name")
            or f.get("profile_id")
            or f.get("id")
            or not 0.75 <= quality <= 1
            or f.get("is_frontal") is False
        ):
            return _discard(key)
        _observe(key, f.get("embedding") or f.get("face_descriptor"), track)
    except Exception:
        _discard(key)
        _log.debug("Skipped malformed face sample", exc_info=True)


def observe_voice(device_id, req, embedding, seconds):
    if not _ENABLED or not device_id or seconds < 1.0:
        return
    key = (str(device_id), "voice")
    try:
        _observe(key, embedding, req or None)
    except Exception:
        _discard(key)
        _log.debug("Skipped malformed voice sample", exc_info=True)


def _observe(key, values, token):
    now = time.monotonic()
    face = key[1] == "face"
    v = _unit(values)
    if not v or len(v) != (512 if face else 256):
        return _discard(key)
    with _lock:
        if key in _pending or now < _cooldown.get(key, 0):
            return
        for k in list(_slots):
            if now - _slots[k]["start"] > (15 if k[1] == "face" else 90):
                del _slots[k]
        for k in list(_cooldown):
            if now >= _cooldown[k]:
                del _cooldown[k]
        s = _slots.get(key)
        if s and (
            now - s["last"] > (4 if face else 45)
            or (face and token != s["track"])
            or any(_score(v, p) < (0.62 if face else 0.65) for p in s["vectors"])
        ):
            s = None
        if not s:
            if len(_slots) >= 256:
                _slots.pop(next(iter(_slots)))
            s = _slots[key] = dict(start=now, wall=time.time(), last=now, track=token, ids=set(), vectors=[])
        elif now - s["last"] < (0.5 if face else 1.0):
            return
        if not face and token:
            if token in s["ids"]:
                return
            s["ids"].add(token)
        s["vectors"].append(v)
        s["last"] = now
        if len(s["vectors"]) < (5 if face else 3):
            return
        del _slots[key]
        if len(_pending) >= 32:
            return
        mean = _unit([sum(xs) for xs in zip(*s["vectors"], strict=True)])
        ticket = _pending[key] = object()
        _worker.submit(_save, key, mean, s["wall"], ticket)


def _save(key, mean, since, ticket):
    did, kind = key
    try:
        from deskbot_server.dao.memory_store import device_guard
        from deskbot_server.service import people_service

        # Device transfer and cache invalidation use this same per-device lock.
        with device_guard(did):
            with _lock:
                if _pending.get(key) is not ticket:
                    return
            name = _PREFIX[kind] + secrets.token_hex(4)
            people_service.enroll(did, kind, name, list(mean), 0.32 if kind == "face" else 0.42, automatic_since=since)
    except ValueError:
        _log.debug("Skipped ineligible or duplicate %s sample", kind)
    except Exception as exc:
        _log.warning("Auto-enrollment skipped (%s, %s)", kind, type(exc).__name__)
    finally:
        with _lock:
            if _pending.get(key) is ticket:
                del _pending[key]
                _cooldown[key] = time.monotonic() + 20
