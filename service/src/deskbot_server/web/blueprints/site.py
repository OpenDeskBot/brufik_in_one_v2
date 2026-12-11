from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from deskbot_server.controller.decorators import access
from deskbot_server.web.rom_releases import published_releases, release_directory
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


@router.get("/firmware/{filename}")
@access("public")
def download_rom(filename: str):
    return release_download(filename)


def release_download(filename: str):
    for release in published_releases():
        if release["filename"] == filename:
            return FileResponse(release_directory(release) / filename, media_type="application/octet-stream", filename=filename)
    raise HTTPException(status_code=404, detail="固件未发布")


ENDPOINTS = {"site.index": "/", "site.health": "/health"}
