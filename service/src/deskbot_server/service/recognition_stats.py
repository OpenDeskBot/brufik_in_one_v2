"""Bounded per-device diagnostics. No names, recordings, frames or vectors in metrics."""

import asyncio
import logging
import math
import threading
import time
import uuid
from collections import deque

from deskbot_server.dao import memory_store as store
from deskbot_server.db.models import MemoryIdentity, PersonDetails

_lock = threading.Lock()
_windows = {}
_last_write = {}
_pending = set()
_latest = {}
_reviews = {}


def clear(did):
    with _lock:
        _windows.pop(did, None)
        _last_write.pop(did, None)
        _latest.pop(did, None)
        _reviews.pop(did, None)


def review(did, kind, token, correct):
    if not isinstance(kind, str) or not isinstance(correct, bool):
        raise ValueError("核对结果无效")
    with _lock:
        latest = _latest.get(did, {}).get(kind)
        if not latest or latest["token"] != token or time.time() - latest["time"] > 60:
            raise ValueError("结果已更新或过期，请刷新后核对")
        _reviews.setdefault(did, {}).setdefault(kind, deque(maxlen=200)).append(correct)
        del _latest[did][kind]


def summary(did):
    result = {}
    with _lock:
        for kind, samples in _windows.get(did, {}).items():
            times = sorted(ms for _, ms in samples)
            reviews = _reviews.get(did, {}).get(kind, ())
            result[kind] = dict(
                reviewed=len(reviews),
                errors=reviews.count(False),
                count=len(samples),
                matched=sum(hit for hit, _ in samples),
                p95_ms=round(times[math.ceil(0.95 * len(times)) - 1], 1),
            )
            latest = _latest.get(did, {}).get(kind)
            if latest and time.time() - latest["time"] <= 60:
                result[kind]["latest"] = dict(latest)
    return result


def _save_seen(did, identities, stamp, epoch):
    with store.write(did, epoch, refresh=False) as (db, _):
        for pid in {row.person_id for key in identities if (row := db.get(MemoryIdentity, (did, key)))}:
            detail = db.get(PersonDetails, (did, pid))
            if not detail:
                db.add(PersonDetails(device_id=did, person_id=pid, last_seen=stamp))
            else:
                detail.last_seen = max(stamp, detail.last_seen or 0)


async def _persist(*args):
    try:
        await asyncio.to_thread(_save_seen, *args)
    except Exception:
        logging.getLogger("deskbot-server").debug("skipped last-seen update", exc_info=True)


def record(did, kind, ids, elapsed):
    stamp = time.time()
    with _lock:
        window = _windows.setdefault(did, {}).setdefault(kind, deque(maxlen=200))
        window.append((bool(ids), elapsed))
        # Hold one stable result for manual review while consecutive frames agree.
        latest = _latest.setdefault(did, {})
        if len(ids) == 1:
            old = latest.get(kind)
            if not old or old["sample_id"] != ids[0] or stamp - old["time"] > 60:
                latest[kind] = dict(sample_id=ids[0], time=stamp, token=uuid.uuid4().hex)
        else:
            latest.pop(kind, None)
    if not ids:
        return
    snap = store.cached(did)
    if not snap:
        return
    keys = []
    with _lock:
        seen = _last_write.setdefault(did, {})
        for sid in ids:
            key = f"{kind}:{sid}"
            pid = snap.identities.get(key)
            if pid and stamp - seen.get(pid, 0) >= 60:
                keys.append(key)
                seen[pid] = stamp
    if keys:
        task = asyncio.create_task(_persist(did, keys, stamp, snap.epoch))
        _pending.add(task)
        task.add_done_callback(_pending.discard)
