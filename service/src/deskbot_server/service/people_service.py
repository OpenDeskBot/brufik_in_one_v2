"""Device-owned people and biometric samples share the memory store's write transaction."""

from __future__ import annotations

import json
import math
import uuid
from datetime import UTC

from sqlalchemy import select

from deskbot_server.dao import memory_store as store
from deskbot_server.db.models import (
    Device,
    DeviceProfileFace,
    DeviceProfileVoice,
    MemoryEntry,
    MemoryIdentity,
    MemoryPerson,
    PersonDetails,
)
from deskbot_server.model.memory import clean_text, now_iso
from deskbot_server.service import face_profile_service, voice_profile_service
from deskbot_server.service.application import face_snapshot_cache, voice_snapshot_cache

MODELS = {"face": DeviceProfileFace, "voice": DeviceProfileVoice}
MAX_SAMPLES = 5


def _name(value):
    value = clean_text(value, maximum=64)
    if not value.isprintable() or value in ("未知", "未知说话人", "公共记忆"):
        raise ValueError("请使用有效人物姓名")
    return value


def _person(db, did, pid):
    if not isinstance(pid, str) or pid == store.PUBLIC or not (p := db.get(MemoryPerson, (did, pid))):
        raise ValueError("当前设备没有这个人物")
    return p


def _new(db, did, name):
    p = MemoryPerson(
        device_id=did,
        id="p" + uuid.uuid4().hex[:24],
        name=_name(name),
        aliases=json.dumps([name]),
        updated_at=now_iso(),
    )
    db.add(p)
    db.flush()
    return p


def _profiles(db, did, model):
    return list(db.scalars(select(model).filter_by(device_id=did).order_by(model.id)))


def _links(db, did):
    return {r.identity: r for r in db.scalars(select(MemoryIdentity).filter_by(device_id=did))}


def _refresh(did, kinds):
    from deskbot_server.service.recognition_stats import clear

    clear(did)
    if "face" in kinds:
        face_profile_service._bump_version()
        face_snapshot_cache.clear_device(did)
    if "voice" in kinds:
        voice_profile_service._bump_version()
        voice_snapshot_cache.clear_device(did)


def enroll(did, kind, name, descriptor, threshold, *, person_id=None, expected_epoch=None, link_memory=True,
           automatic_since=None):
    """Store diverse samples under a single identity. Never infer ownership from a name alone."""
    model = MODELS[kind]
    if not did:
        raise ValueError("device_id required")
    if not str(name or "").strip():
        raise ValueError("name required")
    name = _name(name)
    if not isinstance(descriptor, list) or len(descriptor) != (256 if kind == "voice" else 512):
        raise ValueError("embedding required，样本不完整，请重新录入")
    if any(type(x) not in (float, int) for x in descriptor):
        raise ValueError("样本格式无效")
    norm = math.hypot(*descriptor)
    if not math.isfinite(norm) or norm < 1e-8:
        raise ValueError("样本无效，请重新录入")
    vector = [float(x) / norm for x in descriptor]
    with store.write(did, expected_epoch) as (db, _):
        if automatic_since is not None:
            device = db.scalar(select(Device).filter_by(device_id=did))
            agent = json.loads(device.conversation_param or "{}").get("agent") or {}
            claimed = device.claimed_at
            if (not device.owner_user_id or agent.get("face" if kind == "face" else "voiceprint", True) is not True
                    or (claimed and claimed.replace(tzinfo=UTC).timestamp() >= int(automatic_since))):
                raise ValueError("设备未绑定、录入已关闭或样本早于绑定时间")
            link_memory = agent.get("memory", True) is True
        links = _links(db, did)
        p = _person(db, did, person_id) if person_id is not None else None
        if p and (not link_memory or p.name != name):
            raise ValueError("姓名和已选人物不一致，请核对人物")
        ranked = []
        for row in _profiles(db, did, model):
            link = links.get(f"{kind}:{row.id}")
            score = voice_profile_service.voice_cosine_similarity(vector, json.loads(row.descriptor))
            ranked.append((score, row, link.person_id if link else None))
        ranked.sort(key=lambda r: r[0], reverse=True)
        best, matched, owner = ranked[0] if ranked else (-1, None, None)
        if automatic_since is not None:
            prefix = name.partition("-")[0] + "-"
            if best >= threshold or sum(row.name.startswith(prefix) for _, row, _ in ranked) >= 32:
                raise ValueError("样本与已有档案相似或临时档案已满")
        if best >= threshold:
            if any(score >= best - 0.05 and (not owner or other != owner) for score, _, other in ranked[1:]):
                raise ValueError("与多个人物相似，请重新采集清晰样本")
            if matched.name != name or (owner and p and owner != p.id):
                raise ValueError("样本已匹配其他档案，请在「认识的人」中核对或合并")
            if owner and link_memory:
                p = _person(db, did, owner)
        elif p and any(pid == p.id for _, _, pid in ranked):
            raise ValueError("新样本与原档案差异过大，请重新采集")
        elif not p and any(row.name == name for _, row, _ in ranked):
            raise ValueError("已有同名档案，样本未匹配。请在「认识的人」中选择人物或新建同名人物")
        if not p and link_memory:
            p = _new(db, did, name)
        # Nearly identical replays are idempotent. Keep independent views/utterances.
        samples = [(row.id, score) for score, row, pid in ranked if p and pid == p.id]
        count = len(samples)
        # A sequence of pairwise matches must not drift away from the first retained sample.
        if samples and best < 0.85 and min(samples)[1] < max(0.25, threshold - 0.12):
            raise ValueError("新样本与最初样本差异过大，请重新采集")
        if best >= threshold and (best >= 0.85 or not p or not owner):
            row = matched
        else:
            if count >= MAX_SAMPLES:
                raise ValueError("样本已满，请先移除旧样本")
            row = model(
                device_id=did,
                name=name,
                descriptor=json.dumps(vector),
                descriptor_kind="voice" if kind == "voice" else "embedding",
            )
            db.add(row)
            db.flush()
        key = f"{kind}:{row.id}"
        if p and key not in links:
            db.add(MemoryIdentity(device_id=did, identity=key, person_id=p.id))
            p.version += 1
            p.updated_at = now_iso()
        result = dict(
            id=row.id,
            person_id=row.id,
            name=row.name,
            descriptor_kind=row.descriptor_kind,
            memory_status="linked" if p else "disabled",
            memory_person_id=p.id if p else None,
        )
    (voice_profile_service if kind == "voice" else face_profile_service)._bump_version()
    return result


def _details(db, did, pid):
    detail = db.get(PersonDetails, (did, pid))
    if detail is None:
        detail = PersonDetails(device_id=did, person_id=pid, relationship="")
        db.add(detail)
    return detail


def _rename(db, did, p, name):
    p.name = _name(name)
    p.aliases = json.dumps(list(dict.fromkeys([*json.loads(p.aliases), p.name])))
    p.version += 1
    p.updated_at = now_iso()
    links = _links(db, did)
    for kind, model in MODELS.items():
        for row in _profiles(db, did, model):
            link = links.get(f"{kind}:{row.id}")
            if link and link.person_id == p.id:
                row.name = p.name


def manage_sample(did, kind, profile_id, *, new_name=None, expected_person=None):
    """Keep legacy profile endpoints consistent, including SQLite row id reuse after deletion."""
    with store.write(did) as (db, state):
        row = db.scalar(select(MODELS[kind]).filter_by(device_id=did, id=profile_id))
        if not row:
            return None
        link = db.get(MemoryIdentity, (did, f"{kind}:{row.id}"))
        if expected_person is not None and (not link or link.person_id != expected_person):
            raise ValueError("档案归属已变化，请刷新")
        if new_name is None:
            if link:
                _person(db, did, link.person_id).version += 1
                db.delete(link)
                state.epoch = uuid.uuid4().hex
            db.delete(row)
            result = True
        else:
            p = _person(db, did, link.person_id) if link else _new(db, did, new_name)
            if not link:
                db.add(MemoryIdentity(device_id=did, identity=f"{kind}:{row.id}", person_id=p.id))
                db.flush()
            _rename(db, did, p, new_name)
            result = dict(id=row.id, person_id=row.id, name=p.name, descriptor_kind=row.descriptor_kind)
    _refresh(did, MODELS if new_name is not None else [kind])
    if new_name is None and link:
        from deskbot_server.service.memory_service import _notify

        _notify(did, reset=True)
    return result


def _merge(db, did, source, target):
    if source.id == target.id:
        raise ValueError("请选择不同的人物")
    links = _links(db, did)
    for kind in MODELS:
        if (
            sum(k.startswith(kind + ":") and link.person_id in (source.id, target.id) for k, link in links.items())
            > MAX_SAMPLES
        ):
            raise ValueError("合并后同类样本超过 5 份，请先移除多余样本")
    for link in links.values():
        if link.person_id == source.id:
            link.person_id = target.id
    records = list(db.scalars(select(MemoryEntry).filter_by(device_id=did)))
    slots = {e.key: e for e in records if e.person_id == target.id}
    for entry in records:
        if entry.person_id != source.id:
            continue
        if entry.key in slots:
            # Preserve conflicting facts for review; never activate both.
            if slots[entry.key].status == "active" and entry.status == "active":
                entry.status = "superseded"
            entry.key = "merged:" + entry.id
        entry.person_id = target.id
    info = db.get(PersonDetails, (did, source.id))
    if info:
        dest = _details(db, did, target.id)
        dest.relationship = dest.relationship or info.relationship
        dest.last_seen = max(dest.last_seen or 0, info.last_seen or 0) or None
    target.aliases = json.dumps(list(dict.fromkeys(json.loads(target.aliases) + json.loads(source.aliases))))
    db.flush()
    db.delete(source)
    _rename(db, did, target, target.name)


def manage(did, data):
    action = data.get("action")
    pid = data.get("person_id")
    if action == "review":
        from deskbot_server.service.recognition_stats import review

        review(did, data.get("kind"), data.get("token"), data.get("correct"))
        return None
    if action == "capture":
        from deskbot_server.service.application.face_registration import register_face_for_device
        from deskbot_server.service.application.voice_registration import register_voice_for_device

        snap = store.load(did)
        if not isinstance(pid, str) or pid == store.PUBLIC or pid not in snap.people:
            raise ValueError("当前设备没有这个人物")
        args = dict(person_id=pid, memory_epoch=snap.epoch)
        if data.get("kind") == "face":
            from deskbot_server.service.camera_face_service import CameraFaceService

            svc = CameraFaceService()
            if not svc.is_configured() or svc.runtime.mode == "none":
                raise ValueError("人脸识别服务未开启")
            register_face_for_device(did, snap.people[pid]["name"], max_age_s=2, **args)
        elif data.get("kind") == "voice":
            voice = voice_snapshot_cache.get_voice_snapshot(did)
            if not voice or voice["state"] not in ("found", "unknown") or not voice.get("request_id"):
                raise ValueError("请先对小歪完整说一句话，等说完后再点录入")
            register_voice_for_device(
                did, snap.people[pid]["name"], request_id=voice["request_id"], max_age_s=10, **args
            )
        else:
            raise ValueError("请选择录入方式")
        return pid
    if action == "remove_sample":
        kind = data.get("kind")
        sid = data.get("sample_id")
        if (
            not pid
            or not isinstance(kind, str)
            or kind not in MODELS
            or type(sid) is not int
            or not manage_sample(did, kind, sid, expected_person=pid)
        ):
            raise ValueError("样本不存在")
        return pid
    with store.write(did) as (db, state):
        p = _new(db, did, data.get("name")) if action == "create" else _person(db, did, pid)
        if action in ("edit", "create"):
            relation = data.get("relationship", "")
            if not isinstance(relation, str) or len(relation) > 24 or not relation.isprintable():
                raise ValueError("关系最多 24 字")
            _details(db, did, p.id).relationship = relation.strip()
            if action == "edit":
                _rename(db, did, p, data.get("name"))
        elif action == "link":
            kind = data.get("kind")
            sid = data.get("sample_id")
            if not isinstance(kind, str) or kind not in MODELS or type(sid) is not int:
                raise ValueError("样本无效")
            row = db.scalar(select(MODELS[kind]).filter_by(device_id=did, id=sid))
            key = f"{kind}:{sid}"
            if not row or db.get(MemoryIdentity, (did, key)):
                raise ValueError("样本不可用，请刷新")
            if (
                sum(k.startswith(kind + ":") and link.person_id == p.id for k, link in _links(db, did).items())
                >= MAX_SAMPLES
            ):
                raise ValueError("样本已满，请先移除旧样本")
            row.name = p.name
            db.add(MemoryIdentity(device_id=did, identity=key, person_id=p.id))
            p.version += 1
        elif action in ("merge", "delete"):
            if data.get("confirm") != pid or data.get("version") != p.version:
                raise ValueError("请刷新后再次确认操作")
            if action == "merge":
                target = _person(db, did, data.get("target_id"))
                _merge(db, did, p, target)
                p = target
            else:
                links = _links(db, did)
                for kind, model in MODELS.items():
                    for row in _profiles(db, did, model):
                        link = links.get(f"{kind}:{row.id}")
                        if link and link.person_id == pid:
                            db.delete(row)
                db.delete(p)
                p = None
            state.epoch = uuid.uuid4().hex
        else:
            raise ValueError("未知人物操作")
    if action != "create":
        _refresh(did, MODELS)
    if action in ("merge", "delete"):
        from deskbot_server.service.memory_service import _notify

        _notify(did, reset=True)
    return p.id if p else None


def directory(did):
    from deskbot_server.db.engine import new_session
    from deskbot_server.service.memory_service import _active
    from deskbot_server.service.recognition_stats import summary

    snap = store.load(did)
    now = now_iso()
    people = {
        pid: dict(
            id=pid,
            name=p["name"],
            version=p["version"],
            relationship="",
            last_seen=None,
            memory_count=sum(_active(e, now) for e in snap.entries[pid]),
            face=[],
            voice=[],
        )
        for pid, p in snap.people.items()
        if pid != store.PUBLIC
    }
    unlinked = []
    with new_session() as db:
        for d in db.scalars(select(PersonDetails).filter_by(device_id=did)):
            if d.person_id in people:
                people[d.person_id].update(relationship=d.relationship, last_seen=d.last_seen)
        for kind, model in MODELS.items():
            for sid, name in db.execute(select(model.id, model.name).filter_by(device_id=did)):
                pid = snap.identities.get(f"{kind}:{sid}")
                if pid in people:
                    people[pid][kind].append(sid)
                else:
                    unlinked.append(dict(kind=kind, id=sid, name=name))
    stats = summary(did)
    for kind, result in stats.items():
        latest = result.get("latest")
        if latest:
            pid = snap.identities.get(f"{kind}:{latest['sample_id']}")
            if pid in people:
                latest["name"] = people[pid]["name"]
            else:
                result.pop("latest")
    return dict(people=sorted(people.values(), key=lambda p: -(p["last_seen"] or 0)), unlinked=unlinked, stats=stats)
