"""测试辅助：设备在线与绑定。"""

from __future__ import annotations


from contextlib import contextmanager
from types import SimpleNamespace


def mark_device_online(device_id: str) -> None:
    from deskbot_server.service.device_ws_service import DeviceWsService

    svc = DeviceWsService.instance()
    if svc is None:
        svc = DeviceWsService()
    svc._mark_device_online(device_id)


@contextmanager
def pairing_for(user_id, device_id):
    from deskbot_server.service.device_pairing import Pairing
    from deskbot_server.service.device_ws_service import DeviceWsService

    entry = DeviceWsService.instance()._devices[device_id]
    previous = entry.link
    challenge = Pairing(user_id)
    challenge.sent.set()
    entry.link = SimpleNamespace(pairing=challenge, connected=lambda: True, finish_pairing=lambda: None)
    try:
        yield str(challenge.code)
    finally:
        entry.link = previous


def bind_device_online(user_id: str, device_id: str, **kwargs):
    from deskbot_server.service.user_service import UserService

    mark_device_online(device_id)
    with pairing_for(user_id, device_id) as code:
        kwargs.setdefault("claim_code", code)
        return UserService().bind_device(user_id, device_id, **kwargs)
