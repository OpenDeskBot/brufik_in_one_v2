"""One short-lived, account-scoped challenge per live main connection."""
import asyncio
import math
import secrets
import time
from collections import deque

TTL = 60
MAX_ATTEMPTS = 5


class Pairing:
    def __init__(self, account):
        self.account = account
        self.code = 100000 + secrets.randbelow(900000)
        self.deadline = time.monotonic() + TTL
        self.attempts = 0
        self.sent = asyncio.Event()

    def remaining(self):
        return max(0, self.deadline - time.monotonic())

    def verify(self, account, code):
        if (self.account != account or not self.sent.is_set() or not self.remaining()
                or self.attempts >= MAX_ATTEMPTS):
            return False
        self.attempts += 1
        return len(code) == 6 and code.isascii() and secrets.compare_digest(code, str(self.code))


class PairingLimits:
    """Event-loop owned. Covers repeated requests across device reconnects."""
    def __init__(self):
        self.history = {}

    def check(self, key, count, seconds):
        now = time.monotonic()
        if len(self.history) >= 1024:
            self.history = {k: v for k, v in self.history.items() if v[-1] > now - 600}
        times = self.history.setdefault(key, deque())
        while times and times[0] <= now - seconds:
            times.popleft()
        if len(times) >= count:
            raise ValueError("请求过于频繁，请稍后再试")
        times.append(now)


async def request_pairing(hub, account, device_id):
    from deskbot_server.auth.device_key import device_lock
    from deskbot_server.dao import device_mapper
    from deskbot_server.service.device_identity_service import require_device_id
    from deskbot_server.utils.async_helpers import run_blocking

    did = require_device_id(device_id)
    unavailable = "无法下发，请确认设备 ID 正确、设备在线且未绑定"
    if not hub:
        raise ValueError(unavailable)
    hub.pairing_limits.check(("account", account), 5, 60)
    async with device_lock(did):
        device = await run_blocking(device_mapper.get_by_device_id, did)
        entry = hub._devices.get(did)
        link = entry.link if entry and entry.online else None
        if not device or device.owner_user_id or not link or not link.connected() or link.stop.is_set():
            raise ValueError(unavailable)
        if link.websocket.device_hello.get("claim_digits") != 6:
            raise ValueError("请先将机器人升级到支持 6 位验证码的 ROM（0.0.11 或更高）")
        if link.pairing:
            raise ValueError("设备已有绑定请求，请等待本次验证码失效")
        hub.pairing_limits.check(("cooldown", did), 1, TTL)
        hub.pairing_limits.check(("device", did), 3, 600)
        challenge = link.begin_pairing(account)
    # Do not keep the device lock while the main socket writes the state.
    try:
        await asyncio.wait_for(challenge.sent.wait(), timeout=5)
        if not link.connected() or link.pairing is not challenge or not challenge.remaining():
            raise ValueError(unavailable)
        return math.ceil(challenge.remaining())
    except TimeoutError:
        if link.pairing is challenge:
            link.finish_pairing()
        raise ValueError("验证码下发超时，请稍后重试") from None
