"""将 Web 控制台挂到 FastAPI：Session、Jinja、Static、鉴权。"""

from __future__ import annotations

import json
import logging
import re
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import QueryParams
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.sessions import SessionMiddleware

from deskbot_server.db import init_database
from deskbot_server.utils.env import load_dotenv
from deskbot_server.web.rom_releases import published_releases, release_directory
from deskbot_server.web.urls import register_endpoint

logger = logging.getLogger("deskbot-server")

_WEB_DIR = Path(__file__).resolve().parent
_PUBLIC_PREFIXES = ("/login", "/register", "/health", "/docs", "/openapi.json", "/redoc")


@lru_cache(maxsize=1)
def _published_views(path, modified):
    return json.loads(path.read_text(encoding="utf-8"))


class PageAssets(StaticFiles):
    async def get_response(self, path, scope):
        if path.startswith("rom/") and scope["method"] in {"GET", "HEAD"}:
            return self.rom_response(path)
        name = QueryParams(scope["query_string"]).get("page") if path == "views.json" else None
        if name is None or scope["method"] != "GET":
            return await super().get_response(path, scope)
        bundle = Path(self.directory) / "views.json"
        views = _published_views(bundle, bundle.stat().st_mtime_ns)
        if name not in views:
            return JSONResponse({"error": "Unknown view"}, status_code=404)
        sources = {}
        while name and name not in sources:
            source = sources[name] = views[name]
            parent = re.search(r"""{%\s*extends\s+["']([^"']+)["']\s*%}""", source)
            name = parent.group(1) if parent else None
        return JSONResponse(sources)

    @staticmethod
    def rom_response(path):
        releases = published_releases()
        if path == "rom/index.json":
            return JSONResponse(releases, headers={"Cache-Control": "no-store"})
        for release in releases:
            prefix = f"rom/{release['directory']}/"
            if not path.startswith(prefix):
                continue
            name = path[len(prefix):]
            root = release_directory(release)
            manifest = json.loads((root / "manifest.json").read_bytes())
            parts = manifest["builds"][0]["parts"]
            if name in {"catalog.json", "manifest.json"}:
                if name == "catalog.json":
                    parts[-1]["path"] = f"/api/flash/roms/release:{release['filename']}/download"
                return JSONResponse(manifest)
            if any(p["path"] == name for p in parts):
                return FileResponse(root / name, media_type="application/octet-stream")
        return JSONResponse({"error": "固件未发布"}, status_code=404)


def _register_endpoints_from_modules() -> None:
    from deskbot_server.web.blueprints import (
        app2c_bp,
        app_bp,
        auth_bp,
        debug_bp,
        flash_bp,
        maintenance_bp,
        media_bp,
        perception_bp,
        robot_settings_bp,
        site,
    )

    for mod in (site, auth_bp, app_bp, app2c_bp, debug_bp, flash_bp, robot_settings_bp, media_bp, perception_bp, maintenance_bp):
        for name, path in getattr(mod, "ENDPOINTS", {}).items():
            register_endpoint(name, path)


async def _prepare_body(request: Request) -> None:
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        request.state.form = None
        request.state.json = None
        request.state.body = b""
        return
    if request.url.path.startswith(("/api/face-library/", "/api/internal/")):
        return  # These routes handle their own bodies after authorization.
    ctype = (request.headers.get("content-type") or "").lower()
    if "application/json" in ctype:
        try:
            request.state.json = await request.json()
        except Exception:
            request.state.json = None
        request.state.form = None
        request.state.body = b""
        return
    if "multipart/form-data" in ctype or "application/x-www-form-urlencoded" in ctype:
        try:
            request.state.form = await request.form()
        except Exception:
            request.state.form = None
        request.state.json = None
        request.state.body = b""
        return
    try:
        request.state.body = await request.body()
    except Exception:
        request.state.body = b""
    request.state.form = None
    request.state.json = None


def mount_web(app: FastAPI) -> None:
    """在已有 FastAPI app 上挂载 Web 控制台。"""
    from deskbot_server.auth.flecket_provisioning import ensure_flecket_provisioning_token

    ensure_flecket_provisioning_token()
    load_dotenv()
    init_database()

    from deskbot_server.auth.web_secret import resolve_web_secret_key

    secret = resolve_web_secret_key()

    from deskbot_server.web.pages import PUBLIC_DIR

    static_files = PageAssets(directory=str(PUBLIC_DIR / "shared"))
    app.mount("/static", GZipMiddleware(static_files, minimum_size=1024), name="static")

    _register_endpoints_from_modules()

    from deskbot_server.web.blueprints.app2c_bp import router as app2c_router
    from deskbot_server.web.blueprints.app_bp import router as app_router
    from deskbot_server.web.blueprints.auth_bp import router as auth_router
    from deskbot_server.web.blueprints.debug_bp import router as debug_router
    from deskbot_server.web.blueprints.face_library_bp import router as face_library_router
    from deskbot_server.web.blueprints.flash_bp import router as flash_router
    from deskbot_server.web.blueprints.maintenance_bp import router as maintenance_router
    from deskbot_server.web.blueprints.media_bp import router as media_router
    from deskbot_server.web.blueprints.perception_bp import router as perception_router
    from deskbot_server.web.blueprints.robot_settings_bp import router as robot_settings_router
    from deskbot_server.web.blueprints.site import router as site_router

    @app.middleware("http")
    async def prepare_legacy_body(request: Request, call_next):
        await _prepare_body(request)
        response = await call_next(request)
        if response.status_code == 200 and request.url.path in {"/static/views.json", "/static/page-loader.js", "/static/page-renderer.js", "/static/ui-runtime.js"}:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable" if request.query_params.get("v") else "no-store"
        return response

    from deskbot_server.controller.registry import register_routers
    from deskbot_server.web.pages import browser_router

    register_routers(app, [browser_router(router) for router in (
        site_router, auth_router, app_router, app2c_router, flash_router, face_library_router,
        robot_settings_router, debug_router, media_router, perception_router, maintenance_router,
    )])

    app.add_middleware(
        SessionMiddleware,
        secret_key=secret,
        session_cookie="deskbot_session",
        max_age=604800,
        same_site="lax",
        https_only=False,
    )

    logger.info("Web console mounted on FastAPI (templates=%s)", _WEB_DIR / "templates")
