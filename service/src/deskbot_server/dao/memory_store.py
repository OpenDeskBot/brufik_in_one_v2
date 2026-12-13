"""SQLite and copy-on-write snapshots for the single-process robot service."""

from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert

from deskbot_server.db.engine import init_engine, new_session
from deskbot_server.db.models import Device, MemoryDeviceState, MemoryEntry, MemoryIdentity, MemoryPerson
from deskbot_server.model.memory import MemoryEpochChanged, now_iso
from deskbot_server.service.device_identity_service import require_device_id

PUBLIC = "shared"
_LOCKS = [threading.RLock() for _ in range(64)]


@dataclass(frozen=True)
class Snapshot:
    epoch: str
    people: dict
    identities: dict
    entries: dict


_cache = {}


def device_guard(did):
    require_device_id(did)
    return _LOCKS[hash(did) % len(_LOCKS)]


def cached(did):
    return _cache.get((init_engine(), did))


def evict(did):
    _cache.pop((init_engine(), did), None)


def serialize(row):
    return {
        column.name: getattr(row, column.name)
        for column in MemoryEntry.__table__.columns
        if column.name != "request_key"
    }


def _snapshot(db, did, state):
    people = {
        p.id: dict(
            id=p.id,
            name=p.name,
            aliases=json.loads(p.aliases),
            version=p.version,
            updated_at=p.updated_at,
            modalities=[],
        )
        for p in db.scalars(select(MemoryPerson).filter_by(device_id=did))
    }
    ids = dict(db.execute(select(MemoryIdentity.identity, MemoryIdentity.person_id).filter_by(device_id=did)).all())
    for key, pid in ids.items():
        mode = key.partition(":")[0]
        if mode not in people[pid]["modalities"]:
            people[pid]["modalities"].append(mode)
    entries = {pid: [] for pid in people}
    for row in db.scalars(
        select(MemoryEntry)
        .filter_by(device_id=did)
        .order_by(MemoryEntry.importance.desc(), MemoryEntry.updated_at.desc())
    ):
        entries[row.person_id].append(serialize(row))
    return Snapshot(state.epoch, people, ids, entries)


@contextmanager
def write(did, epoch=None, *, refresh=True):
    with device_guard(did), new_session() as db:
        with db.begin():
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
            state = db.get(MemoryDeviceState, did)
            if epoch is not None and (not state or state.epoch != epoch):
                raise MemoryEpochChanged("记忆已清除或会话已失效")
            if state is None:
                db.execute(insert(Device).values(device_id=did, display_name=did).on_conflict_do_nothing())
                state = MemoryDeviceState(device_id=did)
                db.add(state)
                db.add(MemoryPerson(device_id=did, id=PUBLIC, name="公共记忆", aliases="[]", updated_at=now_iso()))
                db.flush()
            yield db, state
            if refresh:
                db.flush()
                snapshot = _snapshot(db, did, state)
        if refresh:
            _cache[(db.get_bind(), did)] = snapshot


def load(did):
    snap = cached(did)
    if snap is None:
        with write(did):
            pass
        snap = cached(did)
    return snap


def purge_expired():
    now = now_iso()
    expired = (MemoryEntry.expires_at <= now, MemoryEntry.section.in_(("情绪", "健康", "最近关注")))
    with new_session() as db:
        devices = list(db.scalars(select(MemoryEntry.device_id).where(*expired).distinct()))
    for did in devices:
        with write(did) as (db, _):
            query = delete(MemoryEntry).where(MemoryEntry.device_id == did, *expired)
            for pid in set(db.scalars(query.returning(MemoryEntry.person_id))):
                db.get(MemoryPerson, (did, pid)).version += 1
