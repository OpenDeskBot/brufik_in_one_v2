"""测试控制台页面时，由真实浏览器渲染器将静态壳和页面数据合成 HTML。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient


class WebTestClient(TestClient):
    def __init__(self, app: FastAPI):
        super().__init__(app, follow_redirects=False)

    def get(self, url, **kwargs) -> httpx.Response:
        response = super().get(url, **kwargs)
        if response.headers.get("X-Deskbot-Page") != "static":
            return response
        page_url = response.request.url
        data_url = "/api/pages" + page_url.path
        if page_url.query:
            data_url += "?" + page_url.query.decode()
        data = super().get(data_url, headers={"Accept": "application/json"})
        payload = data.json()
        redirect = payload.get("redirect")
        if data.status_code == 401:
            redirect = "/login?next=" + page_url.path
        elif data.status_code == 403:
            redirect = "/home"
        if redirect:
            return httpx.Response(302, headers={"Location": redirect}, request=data.request)
        if not data.is_success or "template" not in payload:
            return data
        shared = Path(__file__).resolve().parents[1] / "src/deskbot_server/public/shared"
        program = """const fs=require('fs');const root=process.argv[1];
const renderer=require(root+'/page-renderer.js');
const views=JSON.parse(fs.readFileSync(root+'/views.json','utf8'));
process.stdout.write(renderer.render(views,JSON.parse(fs.readFileSync(0,'utf8'))));"""
        rendered = subprocess.run(
            ["node", "-e", program, str(shared)], input=json.dumps(payload), text=True, capture_output=True, check=True
        )
        return httpx.Response(
            data.status_code,
            content=rendered.stdout,
            headers={"content-type": "text/html"},
            request=data.request,
        )
