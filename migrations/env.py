"""Alembic 迁移环境：schema 取自环境变量 DB_SCHEMA（不写死）。

S3-SOP 依赖表（sop_skip_reason / sop_step_run）如已存在则跳过创建，只保证本单表可建。
"""
from __future__ import annotations

import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, inspect, text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings, sqlalchemy_url  # noqa: E402
from app.models import Base  # noqa: E402

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name)

target_metadata = Base.metadata
SOP_TABLES = ("sop_skip_reason", "sop_step_run")


def _url() -> str:
    settings = _settings()
    return sqlalchemy_url(settings.database_url, settings.db_schema)


def _settings() -> Settings:
    """每次运行都重新读环境变量：测试会在同一进程里多次 upgrade，schema 不能缓存。"""
    return Settings.from_env()


def include_object(obj, name, type_, reflected, compare_to):
    if type_ == "table" and reflected and name in SOP_TABLES:
        return False
    return True


def run_migrations_offline() -> None:
    schema = _settings().db_schema
    context.configure(
        url=_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        version_table_schema=schema,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    schema = _settings().db_schema
    engine = create_engine(_url(), future=True)
    with engine.begin() as conn:
        conn.execute(text('CREATE SCHEMA IF NOT EXISTS "' + schema + '"'))
        conn.execute(text('SET search_path TO "' + schema + '", public'))
        existing = set(inspect(conn).get_table_names(schema=schema))
        config.attributes["existing_sop_tables"] = sorted(existing & set(SOP_TABLES))
        context.configure(
            connection=conn,
            target_metadata=target_metadata,
            version_table_schema=schema,
            include_object=include_object,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
