from __future__ import annotations

from io import BytesIO
from unittest.mock import patch


def test_webfetch_ok():
    from deskbot_server.service.web_tools import webfetch

    response = BytesIO(b"hello")
    response.headers = {"Content-Type": "text/plain"}
    with patch("deskbot_server.service.web_tools.urllib.request.urlopen", return_value=response):
        out = webfetch("https://example.com")
    assert out["ok"] is True
    assert out["text"] == "hello"


def test_websearch_returns_structure():
    from deskbot_server.service.web_tools import websearch

    payload = '{"AbstractText":"测试摘要","Heading":"标题","RelatedTopics":[]}'.encode()
    with patch("deskbot_server.service.web_tools._http_get", return_value=(200, "application/json", payload)):
        out = websearch("测试")
    assert out["ok"] is True
    assert out["results"]
