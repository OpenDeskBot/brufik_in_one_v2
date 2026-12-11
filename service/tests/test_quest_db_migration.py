"""Removal of the former playbook schema on fresh and upgraded installations."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import inspect

from deskbot_server.db.engine import init_engine
from deskbot_server.db.init_db import init_database
from deskbot_server.db.models import Device, ScheduledTask


@pytest.mark.parametrize("legacy", [False, True])
def test_remove_quest_schema(legacy):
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
            assert "quest_instance" not in schema.get_table_names()
            assert "quest_id" not in {c["name"] for c in schema.get_columns("devices")}
            assert conn.exec_driver_sql("SELECT volume FROM devices WHERE device_id='robot'").scalar_one() == 41
            assert conn.exec_driver_sql("SELECT description FROM scheduled_tasks WHERE device_id='robot'").scalar_one() == "喝水"
            assert conn.exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []
