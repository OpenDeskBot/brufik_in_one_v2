from __future__ import annotations

import os
import threading
from contextvars import ContextVar
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, scoped_session, sessionmaker
from sqlalchemy.pool import NullPool

from deskbot_server.utils.paths import DATA_DIR

_engine = None
_session_factory: scoped_session[Session] | None = None
_init_lock = threading.Lock()
request_scope: ContextVar[object | None] = ContextVar("database_request_scope", default=None)


def _session_scope_key():
    if (key := request_scope.get()) is not None:
        return key
    import asyncio

    try:
        task = asyncio.current_task()
    except RuntimeError:
        task = None
    return task or threading.get_ident()


def default_db_path() -> Path:
    raw = (os.environ.get("DESKBOT_DB_PATH") or "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return (DATA_DIR / "opendesk.db").resolve()


def reset_engine() -> None:
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None


def init_engine(db_path: Path | None = None):
    global _engine, _session_factory
    with _init_lock:
        if _engine is not None:
            return _engine
        path = db_path or default_db_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        url = f"sqlite:///{path}"
        _engine = create_engine(
            url,
            hide_parameters=True,  # Device settings can include provider credentials.
            connect_args={"check_same_thread": False, "timeout": 30},
            poolclass=NullPool,
        )

        @event.listens_for(_engine, "connect")
        def _set_sqlite_pragma(dbapi_conn, _connection_record):
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        _session_factory = scoped_session(
            sessionmaker(bind=_engine, autoflush=False, autocommit=False, expire_on_commit=False),
            scopefunc=_session_scope_key,
        )
        return _engine


def get_session() -> Session:
    if _session_factory is None:
        init_engine()
    assert _session_factory is not None
    return _session_factory()


def remove_session() -> None:
    if _session_factory is not None:
        _session_factory.remove()


def new_session() -> Session:
    """返回调用方独占的 SQL 会话；调用方负责关闭。"""
    if _session_factory is None:
        init_engine()
    assert _session_factory is not None
    return _session_factory.session_factory()
