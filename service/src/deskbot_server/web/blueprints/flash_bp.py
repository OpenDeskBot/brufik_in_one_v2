"""浏览器通过 USB 安装已发布的固件。"""

from fastapi import APIRouter, Request

from deskbot_server.controller.decorators import access
from deskbot_server.web.blueprints.site import release_download
from deskbot_server.web.deps import RequireUser
from deskbot_server.web.pages import page
from deskbot_server.web.view_helpers import ViewAPIRoute, render_template

router = APIRouter(route_class=ViewAPIRoute, tags=["flash"])


@router.get("/flash")
@access("user")
@page("app2c/flash_rom.html")
def flash_page(request: Request, user: RequireUser):
    return render_template(request, "app2c/flash_rom.html", active_nav="flash")


@router.get("/api/flash/roms/release:{filename}/download")
@access("user")
def api_flash_rom_download(filename: str, user: RequireUser):
    return release_download(filename)


ENDPOINTS = {"flash.flash_page": "/flash"}
