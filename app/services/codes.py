"""编码表：从 sop_skip_reason 读取 is_active=True 的编码作为白名单。"""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models.sop import SopSkipReason

FALLBACK_CODE = "other_with_text"


@dataclass(frozen=True)
class CodeEntry:
    code: str
    name: str


def load_active_codes(session: Session, org_id: uuid.UUID) -> list[CodeEntry]:
    rows = session.execute(
        select(SopSkipReason.code, SopSkipReason.name)
        .where(
            SopSkipReason.org_id == org_id,
            SopSkipReason.is_active.is_(True),
            SopSkipReason.deleted_at.is_(None),
        )
        .order_by(SopSkipReason.sort_order, SopSkipReason.code)
    ).all()
    return [CodeEntry(code=r[0], name=r[1]) for r in rows]


def normalize_code(raw: object, active: set[str]) -> tuple[str, bool]:
    """白名单归一：非字符串、空白或不在 is_active 编码表内一律回落到 other_with_text。

    返回 (code, valid)。编码表内的编码原样返回（大小写敏感），不做模糊匹配。
    """
    if not isinstance(raw, str):
        return FALLBACK_CODE, False
    code = raw.strip()
    if code in active:
        return code, True
    return FALLBACK_CODE, False
