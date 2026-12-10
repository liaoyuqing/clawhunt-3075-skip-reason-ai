"""测试夹具：schema 一律来自 TEST_DB_SCHEMA（缺省 c3075_test），每个测试用例前重建。"""
from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = (os.environ.get("TEST_DB_SCHEMA") or "c3075_test").strip()
DB_URL = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL") or ""


def _admin_engine():
    if not DB_URL:
        pytest.skip("缺少 TEST_DATABASE_URL / DATABASE_URL，跳过 PG 用例")
    return create_engine(DB_URL, future=True)


def apply_migrations(schema: str) -> None:
    """用 Alembic 建表：schema 走 DB_SCHEMA 环境变量，和线上用法完全一致。"""
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.attributes["configure_logger"] = False
    cfg.attributes["target_schema"] = schema
    command.upgrade(cfg, "head")


def _pin_env(schema: str) -> None:
    """把测试用到的环境变量钉住：DB_SCHEMA/TEST_DB_SCHEMA/DATABASE_URL 指向同一库同一 schema。

    在导入 app 之前完成，避免 Alembic 进程内缓存或引擎缓存读到别的 schema。
    """
    os.environ["DB_SCHEMA"] = schema
    os.environ["TEST_DB_SCHEMA"] = schema
    os.environ["DATABASE_URL"] = DB_URL
    os.environ["TEST_DATABASE_URL"] = DB_URL


_pin_env(SCHEMA)


@pytest.fixture(scope="session", autouse=True)
def _schema_ready():
    engine = _admin_engine()
    with engine.begin() as conn:
        conn.execute(text('DROP SCHEMA IF EXISTS "' + SCHEMA + '" CASCADE'))
    _pin_env(SCHEMA)
    from app import db as app_db

    app_db.reset_engine()
    apply_migrations(SCHEMA)
    yield
    app_db.reset_engine()
    with engine.begin() as conn:
        conn.execute(text('DROP SCHEMA IF EXISTS "' + SCHEMA + '" CASCADE'))
    engine.dispose()


@pytest.fixture()
def engine(_schema_ready):
    from app.config import Settings, sqlalchemy_url

    settings = Settings.from_env()
    eng = create_engine(sqlalchemy_url(DB_URL, SCHEMA), future=True)
    yield eng
    eng.dispose()


@pytest.fixture()
def session(engine):
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    s = factory()
    try:
        yield s
        s.commit()
    finally:
        s.close()


@pytest.fixture()
def org_id() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture()
def site_id() -> uuid.UUID:
    return uuid.uuid4()


def settings_for(threshold: float = 0.72):
    from app.config import Settings

    env = {
        "DATABASE_URL": DB_URL,
        "DB_SCHEMA": SCHEMA,
        "SKIP_REASON_CONFIDENCE_THRESHOLD": str(threshold),
    }
    return Settings.from_env(env)
