# -*- coding: utf-8 -*-
"""数据库连接与 migration 检查。"""

import logging
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError as SQLAlchemyProgrammingError
from sqlalchemy.orm import sessionmaker

from ..settings import Settings

logger = logging.getLogger("snowluma.web")

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


def create_db_engine(settings: Settings):
    url = (
        f"mysql+pymysql://{settings.db_user}:{settings.db_password}"
        f"@{settings.db_host}:{settings.db_port}/{settings.db_name}"
        "?charset=utf8mb4"
    )
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_recycle=1800,
        pool_size=settings.db_pool_max,
        max_overflow=0,
        connect_args={
            "connect_timeout": settings.db_connect_timeout,
            "autocommit": False,
        },
    )


def make_session_factory(engine) -> sessionmaker:
    return sessionmaker(bind=engine, expire_on_commit=False)


def check_and_migrate(engine) -> None:
    """检查并执行版本化 migration；数据库不可用或失败时抛异常阻止启动。"""
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    applied = _applied_versions(engine)
    for sql_file in sorted(MIGRATIONS_DIR.glob("*.sql")):
        version = int(sql_file.stem.split("_", 1)[0])
        if version in applied:
            continue
        logger.info("执行 migration %s", sql_file.name)
        with engine.begin() as conn:
            for statement in sql_file.read_text(encoding="utf-8").split(";"):
                # 逐条执行并剥离注释行；不按首字符过滤整条语句
                cleaned = "\n".join(
                    line for line in statement.splitlines()
                    if not line.strip().startswith("--")
                ).strip()
                if cleaned:
                    conn.execute(text(cleaned))
            conn.execute(
                text("INSERT INTO schema_migrations (version) VALUES (:v)"),
                {"v": version},
            )
        applied.add(version)
    logger.info("数据库 schema 已就绪（已应用 migration：%s）", sorted(applied))


def _applied_versions(engine) -> set:
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT version FROM schema_migrations")).fetchall()
            return {int(r[0]) for r in rows}
    except SQLAlchemyProgrammingError:
        # schema_migrations 表尚未创建，由 001_init.sql 建立
        return set()


def record_runtime_event(engine, kind: str, summary: str) -> None:
    """写入运行事件摘要（失败不影响主流程）。"""
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO runtime_events (kind, summary) "
                    "VALUES (:k, :s)"),
                {"k": kind[:32], "s": summary[:255]},
            )
            conn.execute(text(
                "DELETE FROM runtime_events WHERE id NOT IN ("
                "SELECT id FROM (SELECT id FROM runtime_events "
                "ORDER BY id DESC LIMIT 200) t)"))
    except Exception:
        logger.debug("运行事件写入失败（忽略）", exc_info=True)
