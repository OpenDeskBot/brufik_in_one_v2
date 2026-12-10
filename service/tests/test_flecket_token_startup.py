import os
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from deskbot_server.auth import flecket_provisioning as provisioning
from deskbot_server.controller.app import create_fastapi_app


@pytest.fixture
def dotenv(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    monkeypatch.setattr(provisioning, "ENV_FILE", path)
    monkeypatch.delenv(provisioning.TOKEN_NAME, raising=False)
    return path


def test_generated_startup_token_authenticates_after_restart(dotenv, monkeypatch):
    name = provisioning.TOKEN_NAME
    with TestClient(create_fastapi_app()) as client:
        value = os.environ[name]
        assert len(value) >= 40
        assert dotenv.read_text() == f"{name}={value}\n"
        if os.name != "nt":
            assert dotenv.stat().st_mode & 0o077 == 0
        # 404 for this missing device confirms the credential passed authorization.
        response = client.put("/api/internal/devices/missing/flecket", headers={"Authorization": f"Bearer {value}"},
                              json={"model": "a", "api_key": "unused", "voice": ""})
        assert response.status_code == 404
    monkeypatch.delenv(name)
    before = dotenv.stat().st_mtime_ns
    with TestClient(create_fastapi_app()):
        assert os.environ[name] == value and dotenv.stat().st_mtime_ns == before


def test_blank_token_preserves_settings_and_imports_existing_process_token(dotenv, monkeypatch):
    name = provisioning.TOKEN_NAME
    dotenv.write_bytes(f"# existing\r\nOTHER=value\r\nexport {name}=''".encode())
    token = "preconfigured#token"
    monkeypatch.setenv(name, token)
    provisioning.ensure_flecket_provisioning_token()
    assert dotenv.read_bytes().startswith(b"# existing\r\nOTHER=value\r\n")
    assert dotenv.read_text().count(name) == 1
    monkeypatch.delenv(name)
    provisioning.ensure_flecket_provisioning_token()
    assert os.environ[name] == token


def test_concurrent_initialization_generates_once(dotenv, monkeypatch):
    generate = Mock(wraps=provisioning.secrets.token_urlsafe)
    monkeypatch.setattr(provisioning.secrets, "token_urlsafe", generate)
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(lambda _: provisioning.ensure_flecket_provisioning_token(), range(12)))
    generate.assert_called_once_with(32)
    assert dotenv.read_text().splitlines() == [f"{provisioning.TOKEN_NAME}={os.environ[provisioning.TOKEN_NAME]}"]
