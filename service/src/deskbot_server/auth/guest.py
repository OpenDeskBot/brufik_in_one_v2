"""Continuity for ordinary devices, separate from the strict-auth allowlist."""
import hashlib

from sqlalchemy import select

from deskbot_server.db.models import Device

_PREFIX = "guest-p256:"


def fingerprint(encoded):
    return _PREFIX + hashlib.sha256(bytes.fromhex(encoded)).hexdigest()


def guest_pin(device):
    value = device.access_token_hash if device else None
    return value if value and value.startswith(_PREFIX) else None


def clear_guest(tx, did, *, matching=None):
    device = tx.scalar(select(Device).filter_by(device_id=did))
    pin = guest_pin(device)
    if not pin:
        return False
    if matching is not None and pin != fingerprint(matching):
        raise ValueError("公钥与已使用此编号的设备不匹配")
    device.access_token_hash = None
    return True
