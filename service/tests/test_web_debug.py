from deskbot_server.web.app import create_app, web_debug_enabled
from tests.web_test_client import WebTestClient


def test_web_debug_enabled_default_false(monkeypatch):
    monkeypatch.delenv("DESKBOT_WEB_DEBUG", raising=False)
    assert web_debug_enabled() is False


def test_web_debug_enabled_truthy_values(monkeypatch):
    for val in ("1", "true", "yes", "on", "TRUE"):
        monkeypatch.setenv("DESKBOT_WEB_DEBUG", val)
        assert web_debug_enabled() is True


def test_web_debug_enabled_falsy_values(monkeypatch):
    for val in ("0", "false", "no", "off", "", "maybe"):
        monkeypatch.setenv("DESKBOT_WEB_DEBUG", val)
        assert web_debug_enabled() is False


def test_static_css_accessible_without_login():
    client = WebTestClient(create_app())
    resp = client.get("/static/theme.css")
    assert resp.status_code == 200
    assert "text/css" in (resp.headers.get("content-type", ""))
    assert b"agent-theme" in resp.content or len(resp.content) > 100
