# -*- coding: utf-8 -*-
"""ORM 模型（SQLAlchemy 2.0，兼容 MySQL 5.7）。"""

from datetime import datetime

from sqlalchemy import (
    BigInteger, Boolean, CHAR, Date, DateTime, DECIMAL, Integer,
    String, Text, VARBINARY, func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class AppUser(Base):
    __tablename__ = "app_users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True,
                                    autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16))  # admin / viewer
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(
        DateTime(3), nullable=True)
    last_login_at: Mapped[datetime | None] = mapped_column(
        DateTime(3), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(3), server_default=func.now(3))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(3), server_default=func.now(3), onupdate=func.now(3))


class WebSession(Base):
    __tablename__ = "web_sessions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True,
                                    autoincrement=True)
    token_hash: Mapped[str] = mapped_column(CHAR(64), unique=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    csrf_token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(3), server_default=func.now(3))
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(3), server_default=func.now(3))
    idle_expires_at: Mapped[datetime] = mapped_column(DateTime(3))
    absolute_expires_at: Mapped[datetime] = mapped_column(
        DateTime(3), index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(3), nullable=True)


class BotSetting(Base):
    """singleton 主配置记录（id=1），字段值存 bot_setting_values。"""
    __tablename__ = "bot_settings"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(3), server_default=func.now(3))


class BotSettingValue(Base):
    __tablename__ = "bot_setting_values"

    setting_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    field_name: Mapped[str] = mapped_column(String(64), primary_key=True)
    field_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_secret: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(3), server_default=func.now(3), onupdate=func.now(3))


class DualPartner(Base):
    __tablename__ = "dual_partners"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True,
                                    autoincrement=True)
    sort_order: Mapped[int] = mapped_column(Integer, unique=True)
    dao_id: Mapped[str] = mapped_column(String(64))
    count: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(3), server_default=func.now(3))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(3), server_default=func.now(3), onupdate=func.now(3))


class GiftWhitelist(Base):
    """自动赠送灵石名单（名单玩家 @挂机号 发送「接收码」触发）。"""
    __tablename__ = "gift_whitelist"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True,
                                    autoincrement=True)
    sort_order: Mapped[int] = mapped_column(Integer, unique=True)
    qq: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(3), server_default=func.now(3))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(3), server_default=func.now(3), onupdate=func.now(3))


class CustomCommand(Base):
    __tablename__ = "custom_commands"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True,
                                    autoincrement=True)
    sort_order: Mapped[int] = mapped_column(Integer, unique=True)
    time: Mapped[str] = mapped_column(String(5))
    command: Mapped[str] = mapped_column(String(255))
    count: Mapped[int] = mapped_column(Integer, default=1)
    interval: Mapped[int] = mapped_column("interval", Integer, default=0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(3), server_default=func.now(3), onupdate=func.now(3))


class CaptchaAiProvider(Base):
    __tablename__ = "captcha_ai_providers"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True,
                                    autoincrement=True)
    sort_order: Mapped[int] = mapped_column(Integer, unique=True)
    name: Mapped[str] = mapped_column(String(64))
    api_key_enc: Mapped[bytes] = mapped_column(VARBINARY(512))
    base_url: Mapped[str] = mapped_column(String(255))
    model: Mapped[str] = mapped_column(String(128))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(3), server_default=func.now(3))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(3), server_default=func.now(3), onupdate=func.now(3))


class CaptchaAiSetting(Base):
    __tablename__ = "captcha_ai_settings"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    timeout: Mapped[int] = mapped_column(Integer, default=60)
    confidence_threshold: Mapped[float] = mapped_column(
        DECIMAL(3, 2), default=0.80)
    click_action: Mapped[str] = mapped_column(
        String(64), default="click_inline_keyboard_button")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(3), server_default=func.now(3), onupdate=func.now(3))


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True,
                                    autoincrement=True)
    actor: Mapped[str] = mapped_column(String(64))
    event: Mapped[str] = mapped_column(String(64), index=True)
    target: Mapped[str | None] = mapped_column(String(128), nullable=True)
    result: Mapped[str] = mapped_column(String(16))
    source_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(3), server_default=func.now(3), index=True)


class RuntimeEvent(Base):
    __tablename__ = "runtime_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True,
                                    autoincrement=True)
    kind: Mapped[str] = mapped_column(String(32))
    summary: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(3), server_default=func.now(3), index=True)
