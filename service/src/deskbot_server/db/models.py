from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    display_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    is_developer: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    devices: Mapped[list[Device]] = relationship(back_populates="owner")


class Device(Base):
    __tablename__ = "devices"
    __table_args__ = (
        UniqueConstraint("device_id", name="uq_devices_device_id"),
        CheckConstraint(
            "length(device_id) BETWEEN 1 AND 128 AND device_id NOT GLOB '*[^A-Za-z0-9_.-]*' "
            "AND trim(device_id, '.') != '' AND device_id NOT IN ('global','quest','services','test','device')",
            name="ck_devices_valid_device_id",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    device_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    # 设备身份独立存在。转赠通过设备服务清理私人数据。
    owner_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    access_token_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    volume: Mapped[int] = mapped_column(Integer, default=80, nullable=False)
    fps: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    version: Mapped[str | None] = mapped_column(String(16), nullable=True)
    auto_reply: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    servo_mode: Mapped[str] = mapped_column(String(16), default="follow", nullable=False)
    idle_mode: Mapped[str] = mapped_column(String(8), default="full", server_default="full", nullable=False)
    conversation_provider: Mapped[str] = mapped_column(String(32), default="flecket", server_default="flecket", nullable=False)
    conversation_param: Mapped[str | None] = mapped_column(Text, nullable=True)
    asr_provider: Mapped[str] = mapped_column(String(32), default="", server_default="", nullable=False)
    asr_param: Mapped[str | None] = mapped_column(Text, nullable=True)
    tts_provider: Mapped[str] = mapped_column(String(32), default="", server_default="", nullable=False)
    # 独立语音适配器按设备保存配置。
    tts_param: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 设备级 LLM provider：空=未配置（回落系统默认 config.yaml llm 段）；
    llm_provider: Mapped[str] = mapped_column(String(64), default="", server_default="", nullable=False)
    # 设备级 LLM 参数（JSON：{"ark": {api_key, model_name, base_url}, "context_window": N}；
    # context_window 影响历史 token 预算；工具恒走原生 function calling 无开关），NULL=未配置
    llm_param: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 独立决策适配器仅在设备显式配置时使用。
    decision_llm_provider: Mapped[str] = mapped_column(
        String(64), default="", server_default="", nullable=False
    )
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    owner: Mapped[User | None] = relationship(back_populates="devices")


class ScheduledTask(Base):
    """设备 cron 定时任务：由 LLM tools 创建，调度器按 next_run_at 触发。"""

    __tablename__ = "scheduled_tasks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["session_id", "device_id"], ["device_session.id", "device_session.device_id"],
            name="fk_scheduled_tasks_device_session", deferrable=True, initially="DEFERRED",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    device_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("devices.device_id", onupdate="CASCADE", ondelete="RESTRICT"), nullable=False, index=True
    )
    description: Mapped[str] = mapped_column(Text, nullable=False)
    cron_expr: Mapped[str] = mapped_column(String(128), nullable=False, default="* * * * *")
    task_kind: Mapped[str] = mapped_column(String(16), nullable=False, default="once")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    session_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active", index=True)
    last_outcome: Mapped[str | None] = mapped_column(String(16), nullable=True)
    result_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DeviceProfileFace(Base):
    """设备已注册人脸档案（原 face_profiles.json 迁入）。"""

    __tablename__ = "device_profile_face"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("devices.device_id", onupdate="CASCADE", ondelete="RESTRICT"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    descriptor: Mapped[str] = mapped_column(Text, nullable=False)
    descriptor_kind: Mapped[str] = mapped_column(String(16), nullable=False, default="embedding")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class DeviceProfileVoice(Base):
    """设备已注册声纹档案（WeSpeaker 256 维 embedding，独立于 device_profile_face）。"""

    __tablename__ = "device_profile_voice"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("devices.device_id", onupdate="CASCADE", ondelete="RESTRICT"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    descriptor: Mapped[str] = mapped_column(Text, nullable=False)
    descriptor_kind: Mapped[str] = mapped_column(String(16), nullable=False, default="voice")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class DeviceMemory(Base):
    """历史记忆表。新记忆不导入、不读写此表。"""

    __tablename__ = "device_memory"
    __table_args__ = (
        UniqueConstraint("device_id", "title", name="uq_device_memory_device_title"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("devices.device_id", onupdate="CASCADE", ondelete="RESTRICT"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(128), nullable=False)
    parent: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)
    retrieved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DeviceSession(Base):
    """设备对话 Session 头。"""

    __tablename__ = "device_session"
    __table_args__ = (UniqueConstraint("id", "device_id", name="uq_device_session_id_device"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    device_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("devices.device_id", onupdate="CASCADE", ondelete="RESTRICT"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(64), nullable=False, default="新对话")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class DeviceSessionMessage(Base):
    """Session 内单条消息。"""

    __tablename__ = "device_session_message"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(36), ForeignKey("device_session.id", ondelete="CASCADE"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class MemoryDeviceState(Base):
    __tablename__ = "memory_device_state"
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.device_id", onupdate="CASCADE"), primary_key=True)
    epoch: Mapped[str] = mapped_column(default=_new_id)
    # Compatibility only. Earlier databases require this non-null column. No data import.
    migrated: Mapped[bool] = mapped_column(default=False)
    last_interaction: Mapped[float] = mapped_column(default=0.0)
    last_greeting: Mapped[float] = mapped_column(default=0.0)
    care_day: Mapped[str] = mapped_column(default="")
    care_count: Mapped[int] = mapped_column(default=0)


class MemoryPerson(Base):
    __tablename__ = "memory_person"
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.device_id", onupdate="CASCADE"), primary_key=True)
    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    aliases: Mapped[str]
    version: Mapped[int] = mapped_column(default=0)
    updated_at: Mapped[str]


class PersonDetails(Base):
    __tablename__ = "person_details"
    __table_args__ = (ForeignKeyConstraint(["device_id", "person_id"], ["memory_person.device_id", "memory_person.id"],
                                           onupdate="CASCADE", ondelete="CASCADE"),)
    device_id: Mapped[str] = mapped_column(primary_key=True)
    person_id: Mapped[str] = mapped_column(primary_key=True)
    relationship: Mapped[str] = mapped_column(default="")
    last_seen: Mapped[float | None]


class MemoryIdentity(Base):
    __tablename__ = "memory_identity"
    __table_args__ = (ForeignKeyConstraint(["device_id", "person_id"], ["memory_person.device_id", "memory_person.id"],
                                          onupdate="CASCADE", ondelete="CASCADE"),)
    device_id: Mapped[str] = mapped_column(primary_key=True)
    identity: Mapped[str] = mapped_column(primary_key=True)
    person_id: Mapped[str]


class MemoryEntry(Base):
    __tablename__ = "memory_entry"
    __table_args__ = (
        ForeignKeyConstraint(["device_id", "person_id"], ["memory_person.device_id", "memory_person.id"],
                             onupdate="CASCADE", ondelete="CASCADE"),
        UniqueConstraint("device_id", "person_id", "key"),
        UniqueConstraint("device_id", "request_key"),
    )
    device_id: Mapped[str] = mapped_column(primary_key=True)
    id: Mapped[str] = mapped_column(primary_key=True)
    person_id: Mapped[str]
    key: Mapped[str]
    text: Mapped[str]
    section: Mapped[str]
    importance: Mapped[int]
    source: Mapped[str]
    status: Mapped[str]
    observed_at: Mapped[str]
    created_at: Mapped[str]
    updated_at: Mapped[str]
    expires_at: Mapped[str | None] = mapped_column(index=True)
    asked_at: Mapped[str | None]
    request_key: Mapped[str | None]
    version: Mapped[int] = mapped_column(default=1)


class DeviceKey(Base):
    __tablename__ = "device_keys"

    device_id: Mapped[str] = mapped_column(String(128), ForeignKey("devices.device_id", onupdate="CASCADE", ondelete="CASCADE"), primary_key=True)
    public_key: Mapped[str] = mapped_column(String(130), nullable=False)


class DevicePolicy(Base):
    """Server-managed enrollment state. User settings never write the factory grant."""
    __tablename__ = "device_policy"

    device_id: Mapped[str] = mapped_column(ForeignKey("devices.device_id", ondelete="CASCADE"), primary_key=True)
    factory_flecket: Mapped[str | None] = mapped_column(Text, nullable=True)
    awaiting_claim: Mapped[bool] = mapped_column(default=False)


class DeviceReset(Base):
    """Committed signed reset receipts survive reconnection and later ownership changes."""
    __tablename__ = "device_resets"

    device_id: Mapped[str] = mapped_column(ForeignKey("devices.device_id", ondelete="CASCADE"), primary_key=True)
    request_id: Mapped[str] = mapped_column(String(32), primary_key=True)


class DeviceAuthSetting(Base):
    """One installation-wide choice. With no row, use the deployment configuration."""
    __tablename__ = "device_auth_setting"
    __table_args__ = (CheckConstraint("id = 1"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    strict: Mapped[bool] = mapped_column(Boolean, nullable=False)
