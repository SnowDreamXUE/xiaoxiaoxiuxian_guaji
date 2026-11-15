# -*- coding: utf-8 -*-
"""环境变量/部署密钥读取。

本模块只负责部署环境配置（数据库连接、应用密钥、监听参数），
不包含机器人业务配置——业务配置保存在 MySQL，由配置服务读取。
"""

import os
from dataclasses import dataclass

DEVELOPMENT = "development"
PRODUCTION = "production"


class SettingsError(RuntimeError):
    """环境变量缺失或非法。"""


def _required(env: str) -> str:
    value = os.environ.get(env, "").strip()
    if not value:
        raise SettingsError(f"缺少环境变量 {env}")
    return value


def _int(env: str, default: int) -> int:
    raw = os.environ.get(env, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as error:
        raise SettingsError(f"环境变量 {env} 必须是整数：{raw!r}") from error


@dataclass(frozen=True)
class Settings:
    db_host: str
    db_port: int
    db_name: str
    db_user: str
    db_password: str
    db_pool_min: int
    db_pool_max: int
    db_connect_timeout: int
    app_secret_key: str
    web_host: str
    web_port: int
    environment: str
    trust_proxy_headers: bool
    bootstrap_admin_username: str
    bootstrap_admin_password: str
    session_cookie_name: str = "snowluma_session"
    # 会话绝对过期 12 小时，闲置过期 2 小时
    session_absolute_seconds: int = 12 * 3600
    session_idle_seconds: int = 2 * 3600


def load_settings() -> Settings:
    environment = os.environ.get("ENVIRONMENT", DEVELOPMENT).strip().lower()
    if environment not in (DEVELOPMENT, PRODUCTION):
        raise SettingsError("ENVIRONMENT 只能是 development 或 production")
    secret = _required("APP_SECRET_KEY")
    if len(secret) < 32:
        raise SettingsError("APP_SECRET_KEY 长度必须至少 32 个字符")
    return Settings(
        db_host=_required("DB_HOST"),
        db_port=_int("DB_PORT", 3306),
        db_name=_required("DB_NAME"),
        db_user=_required("DB_USER"),
        db_password=_required("DB_PASSWORD"),
        db_pool_min=max(_int("DB_POOL_MIN", 1), 1),
        db_pool_max=max(_int("DB_POOL_MAX", 10), 1),
        db_connect_timeout=max(_int("DB_CONNECT_TIMEOUT", 10), 1),
        app_secret_key=secret,
        web_host=os.environ.get("WEB_HOST", "127.0.0.1").strip() or "127.0.0.1",
        web_port=_int("WEB_PORT", 8800),
        environment=environment,
        trust_proxy_headers=os.environ.get("TRUST_PROXY_HEADERS", "") == "1",
        bootstrap_admin_username=os.environ.get(
            "BOOTSTRAP_ADMIN_USERNAME", "").strip(),
        bootstrap_admin_password=os.environ.get(
            "BOOTSTRAP_ADMIN_PASSWORD", ""),
    )
