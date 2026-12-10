"""FastAPI 依赖：会话 / 租户 / 复核人，从请求头与环境变量解析。"""
from __future__ import annotations

import uuid
from typing import Iterator

from fastapi import Depends, Header
from sqlalchemy.orm import Session

from .config import Settings
from .db import get_sessionmaker


def get_settings() -> Settings:
    return Settings.from_env()


def get_db(settings: Settings = Depends(get_settings)) -> Iterator[Session]:
    factory = get_sessionmaker(settings)
    session: Session = factory()
    try:
        yield session
    finally:
        session.close()


def get_org_id(x_org_id: str = Header(default="", alias="X-Org-Id")) -> uuid.UUID:
    """租户一律来自请求头；服务端不接受请求体里的 org_id。"""
    try:
        return uuid.UUID(x_org_id)
    except (ValueError, AttributeError):
        raise ValueError("X-Org-Id 必须是 UUID")


def get_reviewer_id(x_reviewer_id: str = Header(default="", alias="X-Reviewer-Id")) -> uuid.UUID:
    try:
        return uuid.UUID(x_reviewer_id)
    except (ValueError, AttributeError):
        raise ValueError("X-Reviewer-Id 必须是 UUID")
