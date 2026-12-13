"""声纹档案表 SQL Mapper — MyBatis 注解风格。"""

from __future__ import annotations

from deskbot_server.dao.decorators import delete as db_delete
from deskbot_server.dao.decorators import insert as db_insert
from deskbot_server.dao.decorators import select, select_one
from deskbot_server.dao.decorators import update as db_update
from deskbot_server.db.models import DeviceProfileVoice

# ────────────────────────── 查询 ──────────────────────────


@select("SELECT * FROM device_profile_voice WHERE device_id = :device_id ORDER BY id", model=DeviceProfileVoice)
def list_by_device(device_id: str) -> list[DeviceProfileVoice]:
    """列出设备所有声纹档案。"""


@select_one("SELECT * FROM device_profile_voice WHERE id = :id AND device_id = :device_id", model=DeviceProfileVoice)
def get_by_id(id: int, device_id: str) -> DeviceProfileVoice | None:
    """根据主键查找声纹档案。"""


@select("SELECT * FROM device_profile_voice WHERE device_id = :device_id AND name = :name", model=DeviceProfileVoice)
def list_by_device_and_name(device_id: str, name: str) -> list[DeviceProfileVoice]:
    """按设备 + 姓名查找档案（用于同名合并判断）。"""


# ────────────────────────── 写操作 ──────────────────────────


@db_insert(
    """
    INSERT INTO device_profile_voice (device_id, name, descriptor, descriptor_kind, created_at, updated_at)
    VALUES (:device_id, :name, :descriptor, :descriptor_kind, datetime('now'), datetime('now'))
    """
)
def insert(device_id: str, name: str, descriptor: str, descriptor_kind: str) -> int:
    """插入新声纹档案，返回新行自增 id。"""


@db_update(
    """
    UPDATE device_profile_voice
    SET name = :name, descriptor = :descriptor, descriptor_kind = :descriptor_kind, updated_at = datetime('now')
    WHERE id = :id AND device_id = :device_id
    """
)
def update(id: int, name: str, descriptor: str, descriptor_kind: str, device_id: str) -> int:
    """更新声纹档案（姓名 + 向量）。"""


@db_update("UPDATE device_profile_voice SET name = :name, updated_at = datetime('now') WHERE id = :id AND device_id = :device_id")
def update_name(id: int, name: str, device_id: str) -> int:
    """仅更新姓名。"""


@db_delete("DELETE FROM device_profile_voice WHERE id = :id AND device_id = :device_id")
def delete_by_id(id: int, device_id: str) -> int:
    """按主键删除声纹档案。"""


@db_delete("DELETE FROM device_profile_voice WHERE device_id = :device_id")
def delete_by_device(device_id: str) -> int:
    """删除设备所有声纹档案。"""
