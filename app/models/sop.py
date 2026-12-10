"""SOP 引擎相关表。

sop_skip_reason / sop_step_run 属于 S3-SOP 工单，本单只读引用；本单新建的只有
sop_skip_reason_review（复核队列）。迁移里对 SOP 两表做了"已存在则跳过"的兼容处理。
"""
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from .base import Base, TimestampMixin

REVIEW_STATUSES = ("pending", "accepted", "rejected", "edited")


class SopSkipReason(Base, TimestampMixin):
    __tablename__ = "sop_skip_reason"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(48), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (UniqueConstraint("org_id", "code", name="uq_sop_skip_reason_org_code"),)


class SopStepRun(Base, TimestampMixin):
    __tablename__ = "sop_step_run"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    template_name: Mapped[str] = mapped_column(String(120), nullable=False)
    step_name: Mapped[str] = mapped_column(String(120), nullable=False)
    skip_reason_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    skip_reason_code: Mapped[str] = mapped_column(String(48), nullable=False, default="other_with_text")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="skipped")


class SopSkipReasonReview(Base, TimestampMixin):
    """复核队列：AI 建议的唯一落点。批处理只写这张表。"""

    __tablename__ = "sop_skip_reason_review"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    step_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("sop_step_run.id", name="fk_sop_skip_reason_review_step_run_id"), nullable=False, index=True
    )
    suggested_code: Mapped[str] = mapped_column(String(48), nullable=False)
    confidence: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", server_default="pending", index=True)
    priority_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    edited_code: Mapped[str | None] = mapped_column(String(48), nullable=True)
    final_code: Mapped[str | None] = mapped_column(String(48), nullable=True)
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    model_meta: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    def effective_code(self) -> str:
        return self.edited_code if self.status == "edited" and self.edited_code else self.suggested_code
