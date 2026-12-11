from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from deskbot_server.controller.decorators import access
from deskbot_server.infrastructure.flash.rom_flash import RELEASES_DIR
from deskbot_server.web.deps import load_session_user
from deskbot_server.web.pages import page
from deskbot_server.web.view_helpers import ViewAPIRoute, render_template

router = APIRouter(route_class=ViewAPIRoute, tags=["site"])


@router.get("/")
@access('public')
@page('landing.html')
def index(request: Request):
    """产品落地页：未登录展示宣传与登录入口，已登录直接进控制台。

    表情复用「家」页面的 idle 表情场景（data/global/deskbot-face.json），
    与登录后首页渲染同一份数据。
    """
    from deskbot_server.dao.face_expr_scenes_store import load_face_expr_scenes_file

    face_scenes = load_face_expr_scenes_file(seed_if_missing=False) or []
    return render_template(
        request,
        "landing.html",
        signed_in=load_session_user(request) is not None,
        face_scenes=face_scenes,
    )


PUBLIC_ROMS = {"deskbot-69e007d-1fc1ee39.bin", "deskbot-854d9a5-c0f6bb57.bin"}


@router.get("/firmware/{filename}")
@access("public")
def download_rom(filename: str):
    if filename not in PUBLIC_ROMS:
        raise HTTPException(status_code=404, detail="固件未发布")
    path = RELEASES_DIR / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="当前版本的固件尚未安装")
    return FileResponse(path, media_type="application/octet-stream", filename=filename)


ENDPOINTS = {"site.index": "/", "site.health": "/health"}
