"""SQLAlchemy 2 引擎/会话；schema 由 Settings.db_schema 注入（不写死）。"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from .config import Settings, sqlalchemy_url

_engine = None
_factory = None


def get_engine(settings: Settings | None = None):
    global _engine, _factory
    if _engine is None:
        s = settings or Settings.from_env()
        _engine = create_engine(sqlalchemy_url(s.database_url, s.db_schema), pool_pre_ping=True, future=True)
        _factory = sessionmaker(bind=_engine, expire_on_commit=False, future=True)
    return _engine


def get_sessionmaker(settings: Settings | None = None):
    get_engine(settings)
    return _factory


@contextmanager
def session_scope(settings: Settings | None = None) -> Iterator[Session]:
    factory = get_sessionmaker(settings)
    session: Session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def reset_engine() -> None:
    """测试用：丢弃缓存的引擎，便于切换 schema。"""
    global _engine, _factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _factory = None
