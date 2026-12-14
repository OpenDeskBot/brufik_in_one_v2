"""Owner release and signed factory reset share a single data boundary."""
import asyncio
import hashlib
import json
from contextlib import suppress

from sqlalchemy import delete, select

from deskbot_server.auth.guest import fingerprint, guest_pin
from deskbot_server.dao.memory_store import device_guard
from deskbot_server.db.models import (
    Device,
    DeviceKey,
    DevicePolicy,
    DeviceProfileFace,
    DeviceProfileVoice,
    DeviceReset,
    DeviceSession,
    MemoryDeviceState,
    MemoryPerson,
    ScheduledTask,
)
from deskbot_server.db.transaction import transaction
from deskbot_server.service.device_identity_service import require_device_id


def transferred(device_id, request_id):
    with transaction() as tx:
        return tx.get(DeviceReset, (device_id, request_id)) is not None


def binding_revision(device):
    """Identify the claim displayed at confirmation without exposing its owner."""
    if not device or not device.owner_user_id:
        return ""
    return hashlib.sha256(f"{device.device_id}|{device.owner_user_id}|{device.claimed_at}".encode()).hexdigest()


def release(device_id, *, owner=None, request_id=None, verified_key=None, expected_binding=None):
    """Only release ownership once all private data has been removed."""
    from deskbot_server.service import face_profile_service, memory_service, voice_profile_service
    from deskbot_server.service.device_data_service import _wipe_caches, _wipe_files

    did = require_device_id(device_id)
    if bool(owner) == bool(request_id):
        raise ValueError("必须提供当前所有者或设备签名请求")
    with device_guard(did), transaction() as tx:
        tx.connection().exec_driver_sql("BEGIN IMMEDIATE")
        device = tx.scalar(select(Device).filter_by(device_id=did))
        if device is None or (owner and device.owner_user_id != owner):
            return False
        if expected_binding is not None and binding_revision(device) != expected_binding:
            raise ValueError("设备绑定已变化，请重新读取设备")
        if request_id:
            key = tx.get(DeviceKey, did)
            if not verified_key:
                raise ValueError("设备凭证已失效")
            matches = key.public_key == verified_key if key else guest_pin(device) == fingerprint(verified_key)
            if not matches:
                raise ValueError("设备凭证已失效")
            if tx.get(DeviceReset, (did, request_id)):
                return True
            tx.add(DeviceReset(device_id=did, request_id=request_id))
        policy = tx.get(DevicePolicy, did)
        if policy is None:
            policy = DevicePolicy(device_id=did)
            tx.add(policy)
        policy.awaiting_claim = True
        # Only the authenticated internal provisioning API can populate this field.
        grant = json.loads(policy.factory_flecket) if policy.factory_flecket else None
        device.conversation_param = json.dumps({"flecket": grant}, ensure_ascii=False) if grant else None
        device.conversation_provider = "flecket"
        device.asr_param = device.tts_param = device.llm_param = None
        device.access_token_hash = guest_pin(device)
        device.asr_provider = device.tts_provider = device.llm_provider = device.decision_llm_provider = ""
        device.display_name = did
        device.volume, device.fps = 80, 10
        device.auto_reply, device.servo_mode, device.idle_mode = True, "follow", "full"
        device.owner_user_id = device.claimed_at = None
        # SQLite cascades messages, identities, details and memories from their parents.
        for model in (ScheduledTask, DeviceSession, DeviceProfileFace, DeviceProfileVoice,
                      MemoryPerson, MemoryDeviceState):
            tx.execute(delete(model).filter_by(device_id=did))
        tx.flush()
        # A failed filesystem operation must not make the device claimable.
        _wipe_files(did)
        _wipe_caches(did)
        face_profile_service._bump_version()
        voice_profile_service._bump_version()
        memory_service.invalidate(did)
    return True


async def stop_runtime(device_id):
    """Quiesce producers before deleting the previous owner's files and database rows."""
    from deskbot_server.service.camera_face_service import CameraFaceService
    from deskbot_server.service.device_ws_service import DeviceWsService

    hub = DeviceWsService.instance()
    if hub:
        entry = hub._devices.get(device_id)
        if entry and entry.link:
            link = entry.link
            link.stop.set()
            await asyncio.wait_for(link.finished.wait(), timeout=10)
        if entry and hub._devices.get(device_id) is entry:
            await hub._retire_workers(entry)
            hub._devices.pop(device_id, None)
        hub._camera_frame_cache.pop(device_id, None)
        if hub.bus_service:
            hub.bus_service._prune_device(device_id)
    camera = CameraFaceService()
    if camera:
        task = camera._inflight.pop(device_id, None)
        if task and not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        camera._trackers.pop(device_id, None)
        camera._last_inference.pop(device_id, None)
        camera._frame_count.pop(device_id, None)
