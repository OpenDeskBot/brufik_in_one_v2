"""豆包 ASR 的设备级配置。"""

import json
import tempfile
from pathlib import Path

import pytest

from deskbot_server.client.asr.doubao import _mask_secret
from deskbot_server.dao.device_mapper import set_asr_provider, update_asr_param
from deskbot_server.model.settings import AppSettings
from deskbot_server.service.asr_routing import resolve_asr_adapter
from deskbot_server.service.user_service import UserService


@pytest.fixture()
def temp_db(monkeypatch):
    from deskbot_server.db import init_database
    from deskbot_server.db.engine import init_engine, reset_engine

    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "test.db"
        monkeypatch.setenv("DESKBOT_DB_PATH", str(db_path))
        reset_engine()
        init_engine(db_path)
        init_database()
        yield db_path


def _clean_doubao_env(monkeypatch):
    """置空并登记清理：save_* 会直接写 os.environ，setenv 保证 teardown 时被还原。"""
    for name in ("DOUBAO_ASR_API_KEY", "DOUBAO_ASR_RESOURCE_ID", "DOUBAO_ASR_UID", "DOUBAO_ASR_URL"):
        monkeypatch.setenv(name, "")


def _insert_device(device_id: str = "dev-1"):
    """建用户并绑定设备（temp_db fixture 下，先置为在线）。"""
    from tests.device_bind_helpers import bind_device_online

    user = UserService().register(f"{device_id}@example.com", "password1234")
    bind_device_online(user.id, device_id)
    return user


def test_resolve_doubao_device_overrides_env(temp_db, monkeypatch):
    _clean_doubao_env(monkeypatch)
    monkeypatch.setenv("DOUBAO_ASR_API_KEY", "env-key")
    _insert_device()
    set_asr_provider("dev-1", "doubao")
    update_asr_param("dev-1", json.dumps({"doubao": {"api_key": "dev-key"}}))
    adapter = resolve_asr_adapter("dev-1", settings=AppSettings.from_config({}))
    assert adapter._cfg.api_key == "dev-key"  # 设备 asr_param > env


def test_resolve_doubao_masked_param_skipped(temp_db, monkeypatch):
    """防御：asr_param 里存了掩码占位（绕过保存语义）→ 视为缺 key，构造即抛引导错误（无 env 兜底）。"""
    _clean_doubao_env(monkeypatch)
    monkeypatch.setenv("DOUBAO_ASR_API_KEY", "env-key")  # 残留 env 也不应生效
    _insert_device()
    set_asr_provider("dev-1", "doubao")
    update_asr_param("dev-1", json.dumps({"doubao": {"api_key": _mask_secret("x")}}))
    with pytest.raises(RuntimeError, match="API Key"):
        resolve_asr_adapter("dev-1", settings=AppSettings.from_config({}))


def test_unconfigured_asr_has_no_implicit_backend():
    from deskbot_server.model.errors import ServiceNotBoundError

    with pytest.raises(ServiceNotBoundError):
        resolve_asr_adapter(settings=AppSettings.from_config({}))
