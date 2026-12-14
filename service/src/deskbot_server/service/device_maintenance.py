"""Developer-only device management. USB proofs are distinct from network hello proofs."""
import hashlib
import logging
import re
import secrets
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert

from deskbot_server.auth import device_key as auth
from deskbot_server.auth.guest import clear_guest, fingerprint, guest_pin
from deskbot_server.dao.device_key_mapper import set_key
from deskbot_server.db.models import Device, DeviceAuthSetting, DeviceKey, DevicePolicy
from deskbot_server.db.transaction import transaction
from deskbot_server.service import device_transfer
from deskbot_server.service.device_identity_service import ensure_device_identity
from deskbot_server.utils.async_helpers import run_blocking

log = logging.getLogger("deskbot-server")
# One short-lived challenge per developer and USB target, consumed on first attempt.
_pending = {}


def settings():
    with transaction() as tx:
        return dict(strict=auth.strict_auth(tx), registered=tx.scalar(select(func.count()).select_from(DeviceKey)))


def set_strict(strict, user_id):
    if type(strict) is not bool:
        raise ValueError("严格认证必须为布尔值")
    with transaction() as tx:
        tx.execute(insert(DeviceAuthSetting).values(id=1, strict=strict).on_conflict_do_update(
            index_elements=["id"], set_={"strict": strict}))
    log.info("Device authentication strict=%s developer=%s", strict, user_id)
    return settings()


def identity(data):
    did, key = data.get("device_id"), data.get("public_key")
    if not isinstance(did, str) or not auth.ROM_DEVICE_ID.fullmatch(did):
        raise ValueError("设备编号无效")
    auth.public_key(key)
    return did, key


def inspect_device(did, key):
    with transaction() as tx:
        row = tx.get(DeviceKey, did)
        device = tx.scalar(select(Device).filter_by(device_id=did))
        binding = device_transfer.binding_revision(device)
        pin = guest_pin(device)
        policy = tx.get(DevicePolicy, did)
        return dict(device_id=did, registered=bool(row and row.public_key == key),
                    guest=bool(pin and pin == fingerprint(key)),
                    conflict=bool((row and row.public_key != key) or (pin and pin != fingerprint(key))),
                    bound=bool(binding), binding=binding,
                    awaiting_claim=bool(policy and policy.awaiting_claim),
                    fingerprint=hashlib.sha256(bytes.fromhex(key)).hexdigest()[:16])


def challenge(user_id, data):
    did, key = identity(data)
    op = data.get("action")
    if op not in ("enroll", "unbind", "reset"):
        raise ValueError("未知维护操作")
    binding = data.get("binding") if op == "unbind" else None
    if op == "unbind" and (not isinstance(binding, str) or not re.fullmatch(r"[0-9a-f]{64}", binding)):
        raise ValueError("设备未绑定或状态已过期，请重新读取设备")
    now = time.monotonic()
    for item in list(_pending):
        if _pending[item][0] < now:
            _pending.pop(item)
    if len(_pending) >= 512:
        raise ValueError("请求过多，请稍后重试")
    nonce = secrets.token_hex(32)
    _pending[user_id, did] = (now + 60, op, key, nonce, binding)
    return dict(nonce=nonce)


def _enroll(did, key):
    with transaction() as tx:
        tx.connection().exec_driver_sql("BEGIN IMMEDIATE")
        old = tx.get(DeviceKey, did)
        if old:
            if old.public_key != key:
                raise ValueError("公钥冲突，未替换已登记的设备")
            return False
        ensure_device_identity(did, transaction=tx)
        clear_guest(tx, did, matching=key)
        set_key(did, key, transaction=tx)
        # Record unowned status for maintenance, without blocking normal interaction.
        if not tx.scalar(select(Device.owner_user_id).filter_by(device_id=did)):
            policy = tx.get(DevicePolicy, did)
            if policy:
                policy.awaiting_claim = True
            else:
                tx.add(DevicePolicy(device_id=did, awaiting_claim=True))
    return True


async def complete(user_id, data):
    did, key = identity(data)
    op, nonce, signature = (data.get(k) for k in ("action", "nonce", "signature"))
    ticket = _pending.pop((user_id, did), None)
    if not ticket or ticket[0] < time.monotonic() or ticket[1:4] != (op, key, nonce):
        raise ValueError("维护请求已失效，请重新操作")
    if not isinstance(signature, str) or not re.fullmatch(r"[0-9a-f]{128}", signature):
        raise ValueError("串口签名无效")
    message = f"deskbot/usb/1|{op}|{did}|{nonce}".encode()
    try:
        der = utils.encode_dss_signature(int(signature[:64], 16), int(signature[64:], 16))
        auth.public_key(key).verify(der, message, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        raise ValueError("设备签名校验失败") from None
    async with auth.device_lock(did):
        if op == "enroll":
            if await run_blocking(_enroll, did, key):
                await auth._disconnect(did)
        elif op == "unbind":
            state = await run_blocking(inspect_device, did, key)
            if not (state["registered"] or state["guest"]) or not state["bound"]:
                raise ValueError("设备未绑定或公钥不匹配，未执行解绑")
            if state["binding"] != ticket[4]:
                raise ValueError("设备绑定已变化，请重新读取设备")
            await auth._disconnect(did)
            await device_transfer.stop_runtime(did)
            if not await run_blocking(device_transfer.release, did, request_id=nonce[:32],
                                      verified_key=key, expected_binding=ticket[4]):
                raise ValueError("设备解绑失败")
        # USB reset clears local storage only. The browser commits it on the same port.
        log.info("USB maintenance action=%s device=%s developer=%s", op, did, user_id)
        return await run_blocking(inspect_device, did, key)
