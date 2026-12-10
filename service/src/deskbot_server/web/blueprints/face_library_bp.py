"""User-owned device face libraries: inspect without writing, preview once, install at bootstrap."""
from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from deskbot_server.controller.decorators import access
from deskbot_server.controller.decorators.http import SopAPIRoute
from deskbot_server.dao.face_install_store import MAX_UPLOAD, check_archive, install, installed
from deskbot_server.model.face_package import FIELDS
from deskbot_server.model.pb_seq import PbAnim, PbBlock, PbSeq, PbType
from deskbot_server.service.device_ws_service import DeviceWsService
from deskbot_server.web.deps import RequireUser
from deskbot_server.web.session_device import get_current_device_id

router = APIRouter(prefix="/api/face-library", route_class=SopAPIRoute)
GUIDE = Path(__file__).resolve().parents[2] / "public/shared/deskbot-face-design/SKILL.md"


async def _upload(request: Request):
    if request.headers.get("content-type", "").split(";", 1)[0] != "application/zip":
        raise HTTPException(415, "请选择 ZIP 表情包")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_UPLOAD:
            raise HTTPException(413, "ZIP 最大为 4 MiB")
        body.extend(chunk)
    blob = bytes(body)
    try:
        return await asyncio.to_thread(check_archive, blob), blob
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _target(request, device):
    if not device or device != get_current_device_id(request):
        raise HTTPException(403, "请重新选择本人设备")
    return device


@router.get("/guide")
@access("user")
def guide(user: RequireUser):
    return FileResponse(GUIDE, filename="SKILL.md", media_type="text/markdown")


@router.get("/example")
@access("user")
def example(user: RequireUser):
    return FileResponse(GUIDE.with_name("example.zip"), filename="deskbot-face-example.zip", media_type="application/zip")


@router.post("/check")
@access("user")
async def check(request: Request, user: RequireUser):
    pack, _ = await _upload(request)
    return {"library": pack.library, "images": pack.images, "size": pack.size, "digest": pack.digest}


@router.get("/status")
@access("user")
def status(request: Request, user: RequireUser):
    device = get_current_device_id(request)
    pack = installed(device)
    hub = DeviceWsService.instance()
    entry = next((r for r in hub.snapshot() if r["device_id"] == device and r["online"]), {}) if hub else {}
    return {"device": device, "online": bool(entry), "active": entry.get("anim_version"),
            "assigned": pack.library["version"] if pack else None,
            "can_restart": "face_pack_restart_v1" in entry.get("capabilities", [])}


@router.post("/preview")
@access("user")
async def preview(request: Request, user: RequireUser, device: str, digest: str, kind: str, name: str):
    _target(request, device)
    pack, _ = await _upload(request)
    if pack.digest != digest or kind not in ("assets", "phonemes"):
        raise HTTPException(409, "文件或资源已更改，请重新检查")
    lib = pack.library
    asset = next((item for item in lib[kind] if item["id"] == name), None)
    if not asset:
        raise HTTPException(422, "资源不存在")
    hub = DeviceWsService.instance()
    if hub is None:
        raise HTTPException(409, "设备未在线")
    req = uuid.uuid4().hex
    blocks = []
    for i in range(asset["frame_count"]):
        start, count, ms = lib["frames"][asset["frame_offset"] + i]
        elements = {}
        for layer, shape, color, *args in lib["primitives"][start:start + count]:
            if kind == "phonemes" and layer != "mouth":
                continue
            primitive = dict(zip(FIELDS, args[:len(FIELDS)], strict=True), shape=shape, c=color, size=args[-2], text=args[-1])
            elements.setdefault(layer, []).append(primitive)
        block_type = PbType.SINGLE if asset["frame_count"] == 1 else (
            PbType.START if i == 0 else PbType.END if i + 1 == asset["frame_count"] else PbType.CHUNK)
        blocks.append(PbBlock(type=block_type, req=req, idx=i, chunk_ms=ms, anim=(PbAnim(ms=ms, elements=elements),)))
    seq = PbSeq(req=req, entries=tuple(blocks), level=3)
    try:
        async with asyncio.timeout(25):
            outcome = await hub.send_and_wait(device, seq)
    except TimeoutError as exc:
        await hub.interrupt_current_playback(device, reason="preview_timeout", expected_req=req)
        raise HTTPException(504, "设备未确认预览播放完成") from exc
    if not outcome.completed:
        raise HTTPException(409, "设备未完成预览：" + (outcome.reason or outcome.status.value))
    return {"played": True, "device": device}


@router.post("/install")
@access("user")
async def install_package(request: Request, user: RequireUser, device: str, digest: str, restart: bool = False):
    _target(request, device)
    pack, blob = await _upload(request)
    if pack.digest != digest:
        raise HTTPException(409, "文件已变更，请重新检查")
    await asyncio.to_thread(install, device, pack, blob)
    hub = DeviceWsService.instance()
    result = None
    if restart and hub:
        result = await hub.rom_command(device, "reload_face_pack", {"version": pack.library["version"]})
    return {"assigned": pack.library["version"], "restart": result}
