"""Proof of possession, first-use enrollment and signed device handover."""
import asyncio
import json
import re
import secrets
from contextlib import asynccontextmanager

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from websockets.exceptions import ConnectionClosed

from deskbot_server.config import get_config
from deskbot_server.dao import device_mapper
from deskbot_server.dao.device_key_mapper import get_key, remove_key, set_key
from deskbot_server.db.models import DeviceAuthSetting, DevicePolicy
from deskbot_server.db.transaction import transaction
from deskbot_server.pb.media_wire import MEDIA_PROFILE
from deskbot_server.service import device_transfer
from deskbot_server.service.device_identity_service import ensure_device_identity, require_device_id
from deskbot_server.utils.async_helpers import run_blocking

ROM_DEVICE_ID = re.compile(r"brfk_[0-9a-f]{12}")

_active: dict[str, set] = {}
_locks = [asyncio.Lock() for _ in range(64)]


def device_lock(device_id):
    return _locks[hash(device_id) % len(_locks)]


def public_key(encoded: str):
    if not isinstance(encoded, str) or not re.fullmatch(r"04[0-9a-f]{128}", encoded):
        raise ValueError("invalid P-256 public key")
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), bytes.fromhex(encoded))


def _store(device_id, encoded):
    if device_id != require_device_id(device_id):
        raise ValueError("invalid device ID")
    with transaction() as tx:
        if encoded is None:
            return bool(remove_key(device_id, transaction=tx))
        public_key(encoded)
        ensure_device_identity(device_id, transaction=tx)
        return bool(set_key(device_id, encoded, transaction=tx))


async def _disconnect(device_id):
    peers = list(_active.pop(device_id, ()))
    if peers:
        await asyncio.gather(*(asyncio.wait_for(ws.close(code=1008, reason="device_changed"), 2)
                               for ws in peers), return_exceptions=True)


async def provision_key(device_id: str, encoded: str | None):
    async with device_lock(device_id):
        changed = await run_blocking(_store, device_id, encoded)
        if changed:
            await _disconnect(device_id)
        return changed


async def release_by_owner(device_id, user_id):
    did = require_device_id(device_id)
    async with device_lock(did):
        if not await run_blocking(device_mapper.owned_by_active_user, did, user_id):
            return False
        await _disconnect(did)
        await device_transfer.stop_runtime(did)
        return await run_blocking(device_transfer.release, did, owner=user_id)


def verify_hello(raw, device_id, channel, nonce):
    if not isinstance(raw, str) or len(raw) > 512:
        raise ValueError("invalid hello")
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("type") != "hello":
        raise ValueError("invalid hello")
    boot, anim, signature = data.get("boot_id"), data.get("anim_version"), data.get("signature")
    encoded, reset = data.get("public_key"), data.get("reset_id", "")
    if (type(boot) is not int or not 0 <= boot <= 0xffffffff
            or not isinstance(anim, str) or not re.fullmatch(r"[A-Za-z0-9._-]{0,64}", anim)
            or not isinstance(reset, str) or (reset and (channel != "main" or not re.fullmatch(r"[0-9a-f]{32}", reset)))
            or not isinstance(signature, str) or not re.fullmatch(r"[0-9a-f]{128}", signature)):
        raise ValueError("invalid proof")
    message = f"deskbot/2|{channel}|{device_id}|{nonce}|{boot}|{anim}|{reset}".encode()
    der = utils.encode_dss_signature(int(signature[:64], 16), int(signature[64:], 16))
    public_key(encoded).verify(der, message, ec.ECDSA(hashes.SHA256()))
    return {"boot_id": boot, "anim_version": anim}, encoded, reset


def strict_auth(tx):
    setting = tx.get(DeviceAuthSetting, 1)
    if setting is not None:
        return setting.strict
    return get_config().get("server", {}).get("device_auth", "auto") != "auto"


def _authorize(device_id, channel, encoded):
    """Never adopt a previously known identity, including revoked or prepaid devices."""
    with transaction() as tx:
        row = get_key(device_id, transaction=tx)
        if row:
            if row["public_key"] != encoded:
                raise ValueError("key mismatch")
            policy = tx.get(DevicePolicy, device_id)
            return bool(policy and policy.awaiting_claim)
        if channel != "main" or not ROM_DEVICE_ID.fullmatch(device_id):
            raise ValueError("unknown device")
        # Serialize the existence check with first registration across processes, too.
        tx.connection().exec_driver_sql("BEGIN IMMEDIATE")
        if strict_auth(tx) or device_mapper.get_by_device_id(device_id, transaction=tx):
            raise ValueError("device requires explicit enrollment")
        ensure_device_identity(device_id, transaction=tx)
        set_key(device_id, encoded, transaction=tx)
        tx.add(DevicePolicy(device_id=device_id, awaiting_claim=True))
        return True


@asynccontextmanager
async def authenticated_device(ws, device_id, channel):
    nonce = secrets.token_hex(32)
    try:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", device_id):
            raise ValueError("invalid ID")
        async with asyncio.timeout(8):
            await ws.send(json.dumps({"type": "challenge", "profile": MEDIA_PROFILE, "nonce": nonce}))
            raw = await ws.recv()
            ws.device_hello, encoded, reset = verify_hello(raw, device_id, channel, nonce)
        async with device_lock(device_id):
            waiting = await run_blocking(_authorize, device_id, channel, encoded)
            if reset:
                if not await run_blocking(device_transfer.transferred, device_id, reset):
                    await _disconnect(device_id)
                    await device_transfer.stop_runtime(device_id)
                    if not await run_blocking(device_transfer.release, device_id, request_id=reset, verified_key=encoded):
                        raise ValueError("reset failed")
                await ws.send(json.dumps({"type": "reset_done", "id": reset}))
                await ws.close(code=1000, reason="reset_done")
            else:
                if waiting and channel != "main":
                    raise ValueError("unclaimed device")
                ws.awaiting_claim = waiting
                _active.setdefault(device_id, set()).add(ws)
    except (InvalidSignature, ValueError, TimeoutError, ConnectionClosed, RecursionError, OSError):
        await ws.close(code=1008, reason="device_auth_failed")
        yield False
        return
    if reset:
        yield False
        return
    try:
        yield True
    finally:
        peers = _active.get(device_id)
        if peers:
            peers.discard(ws)
            if not peers:
                _active.pop(device_id, None)
