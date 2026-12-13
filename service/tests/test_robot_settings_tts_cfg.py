"""独立 TTS 适配器的设备级配置。"""

import json
import tempfile
from pathlib import Path

import pytest

from deskbot_server.client.tts.doubao import _mask_secret
from deskbot_server.dao.device_mapper import update_tts_param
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
        init_database()  # 含 _migrate_devices_schema（tts_provider / tts_param 列）
        yield db_path


def _insert_device(device_id: str = "dev-1"):
    """建用户并绑定设备（temp_db fixture 下，先置为在线）。"""
    from tests.device_bind_helpers import bind_device_online

    user = UserService().register(f"{device_id}@example.com", "password1234")
    bind_device_online(user.id, device_id)
    return user


def test_resolve_tts_provider_device_and_fallback(temp_db):
    from deskbot_server.service.tts_routing import resolve_tts_provider

    assert resolve_tts_provider(None) == ""  # 匿名 → 默认
    assert resolve_tts_provider("no-such-device") == ""

    _insert_device("dev-1")
    set_provider("dev-1", "doubao")
    assert resolve_tts_provider("dev-1") == "doubao"
    set_provider("dev-1", "bogus")
    assert resolve_tts_provider("dev-1") == ""  # 非法回落


def set_provider(device_id: str, provider: str) -> None:
    from deskbot_server.dao.device_mapper import set_tts_provider as _set

    _set(device_id, provider)


def test_resolve_tts_adapter_doubao_device_overrides_env(temp_db, monkeypatch):
    from deskbot_server.client.tts.doubao import load_doubao_tts_config
    from deskbot_server.client.tts.doubao_phoneme import DoubaoPhonemeTtsAdapter
    from deskbot_server.service.tts_routing import resolve_tts_adapter

    _insert_device("dev-1")
    set_provider("dev-1", "doubao")
    monkeypatch.setenv("DOUBAO_TTS_API_KEY", "env-key")
    update_tts_param("dev-1", json.dumps({"doubao": {"api_key": "dev-key", "sample_rate": "16000"}}))

    adapter = resolve_tts_adapter("dev-1")
    assert isinstance(adapter, DoubaoPhonemeTtsAdapter)
    cfg = load_doubao_tts_config(None, adapter._overrides)
    assert cfg.api_key == "dev-key"  # 设备 > env
    assert cfg.sample_rate == 16000
    assert cfg.audio_format == "pcm"  # 未配置字段回落默认


def test_resolve_tts_adapter_doubao_device_param_only(temp_db, monkeypatch):
    """运行期解析无 env 兜底：设备 tts_param 是唯一密钥源，残留 env 不生效。"""
    from deskbot_server.client.tts.doubao import load_doubao_tts_config
    from deskbot_server.service.tts_routing import resolve_tts_adapter

    _insert_device("dev-1")
    set_provider("dev-1", "doubao")
    monkeypatch.setenv("DOUBAO_TTS_API_KEY", "env-key")  # 残留 env 也不应生效

    adapter = resolve_tts_adapter("dev-1")
    cfg = load_doubao_tts_config(None, adapter._overrides)
    assert cfg.api_key == ""  # 设备未配置 → 空

    update_tts_param("dev-1", json.dumps({"doubao": {"api_key": "dev-key"}}))
    adapter = resolve_tts_adapter("dev-1")
    cfg = load_doubao_tts_config(None, adapter._overrides)
    assert cfg.api_key == "dev-key"  # 设备 tts_param 生效


def test_resolve_tts_adapter_masked_param_skipped(temp_db, monkeypatch):
    """防呆：tts_param 中存了掩码占位 → resolve 跳过；无 env 兜底 → key 空。"""
    from deskbot_server.client.tts.doubao import load_doubao_tts_config
    from deskbot_server.dao.device_mapper import update_tts_param
    from deskbot_server.service.tts_routing import resolve_tts_adapter

    _insert_device("dev-1")
    set_provider("dev-1", "doubao")
    monkeypatch.setenv("DOUBAO_TTS_API_KEY", "env-key")  # 残留 env 也不应生效
    # 绕过保存语义直接入库掩码占位（防御场景）
    update_tts_param("dev-1", '{"doubao": {"api_key": "%s"}}' % _mask_secret("dev-key"))

    adapter = resolve_tts_adapter("dev-1")
    cfg = load_doubao_tts_config(None, adapter._overrides)
    assert cfg.api_key == ""  # 掩码不参与合成，密钥仅设备自配


def test_unconfigured_tts_has_no_implicit_backend():
    from deskbot_server.client.tts.factory import build_tts_adapter
    from deskbot_server.model.errors import ServiceNotBoundError
    from deskbot_server.model.settings import AppSettings
    from deskbot_server.service.tts_routing import resolve_tts_adapter

    settings = AppSettings.from_config({})
    with pytest.raises(ServiceNotBoundError):
        build_tts_adapter(settings)
    with pytest.raises(ServiceNotBoundError):
        resolve_tts_adapter(settings=settings)
