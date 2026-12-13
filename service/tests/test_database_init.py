"""Database initialization must leave existing schema and data alone."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import inspect

from deskbot_server.db.engine import init_engine
from deskbot_server.db.init_db import init_database
from deskbot_server.db.models import Device, ScheduledTask


@pytest.mark.parametrize("legacy", [False, True])
def test_startup_does_not_change_existing_schema(legacy):
    engine = init_engine()
    with engine.begin() as conn:
        conn.execute(Device.__table__.insert().values(device_id="robot", volume=41))
        conn.execute(ScheduledTask.__table__.insert().values(device_id="robot", description="喝水", next_run_at=datetime.now(UTC)))
        if legacy:
            conn.exec_driver_sql("ALTER TABLE devices ADD COLUMN quest_id TEXT")
            conn.exec_driver_sql("UPDATE devices SET quest_id='xiaoy'")
            conn.exec_driver_sql("CREATE TABLE quest_instance (device_id TEXT REFERENCES devices(device_id))")
            conn.exec_driver_sql("INSERT INTO quest_instance VALUES ('robot')")
    for _ in range(2):
        init_database()
        with engine.connect() as conn:
            schema = inspect(conn)
            assert ("quest_instance" in schema.get_table_names()) == legacy
            assert ("quest_id" in {c["name"] for c in schema.get_columns("devices")}) == legacy
            assert conn.exec_driver_sql("SELECT volume FROM devices WHERE device_id='robot'").scalar_one() == 41
            assert conn.exec_driver_sql("SELECT description FROM scheduled_tasks WHERE device_id='robot'").scalar_one() == "喝水"
            assert conn.exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []


def test_required_unmapped_column_blocks_writes_before_startup():
    engine = init_engine()
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE memory_device_state ADD COLUMN migrated BOOLEAN NOT NULL")
    with pytest.raises(RuntimeError, match="memory_device_state.*migrated"):
        init_database()


def test_fresh_database_contains_only_current_tables(tmp_path, monkeypatch):
    from sqlalchemy import create_engine

    from deskbot_server.db import init_db
    from deskbot_server.db.models import Base

    engine = create_engine("sqlite:///" + str(tmp_path / "fresh.db"))
    monkeypatch.setattr(init_db, "init_engine", lambda: engine)
    init_database()
    init_database()
    schema = inspect(engine)
    assert set(schema.get_table_names()) == set(Base.metadata.tables)
    assert "device_memory" not in schema.get_table_names()
    assert "migrated" not in {c["name"] for c in schema.get_columns("memory_device_state")}
    engine.dispose()
