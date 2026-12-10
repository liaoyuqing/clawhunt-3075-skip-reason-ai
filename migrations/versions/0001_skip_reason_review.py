"""复核队列表 sop_skip_reason_review + S3-SOP 依赖表（已存在则跳过）。

Revision ID: 0001_skip_reason_review
Revises:
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0001_skip_reason_review"
down_revision = None
branch_labels = None
depends_on = None


def _ts_columns() -> list:
    return [
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    ]


def upgrade() -> None:
    existing = set(op.get_context().config.attributes.get("existing_sop_tables") or [])
    # S3-SOP 依赖表：仅在不存在时建最小结构，保证本单可独立运行（集成时由 S3-SOP 迁移接管）
    if "sop_skip_reason" not in existing:
        op.create_table(
            "sop_skip_reason",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("code", sa.String(48), nullable=False),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            *_ts_columns(),
            sa.UniqueConstraint("org_id", "code", name="uq_sop_skip_reason_org_code"),
        )
    if "sop_step_run" not in existing:
        op.create_table(
            "sop_step_run",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("template_name", sa.String(120), nullable=False),
            sa.Column("step_name", sa.String(120), nullable=False),
            sa.Column("skip_reason_text", sa.Text(), nullable=True),
            sa.Column("skip_reason_code", sa.String(48), nullable=False, server_default="other_with_text"),
            sa.Column("status", sa.String(24), nullable=False, server_default="skipped"),
            *_ts_columns(),
        )
    op.create_table(
        "sop_skip_reason_review",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("step_run_id", sa.Uuid(), nullable=False),
        sa.Column("suggested_code", sa.String(48), nullable=False),
        sa.Column("confidence", sa.Numeric(4, 3), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("priority_flag", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("edited_code", sa.String(48), nullable=True),
        sa.Column("final_code", sa.String(48), nullable=True),
        sa.Column("reviewer_id", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("model_meta", sa.JSON(), nullable=True),
        *_ts_columns(),
        sa.ForeignKeyConstraint(["step_run_id"], ["sop_step_run.id"],
                                name="fk_sop_skip_reason_review_step_run_id"),
        sa.CheckConstraint("status IN ('pending','accepted','rejected','edited')",
                           name="ck_sop_skip_reason_review_status"),
        sa.CheckConstraint("confidence >= 0 AND confidence <= 1",
                           name="ck_sop_skip_reason_review_confidence"),
    )
    op.create_index("ix_sop_skip_reason_review_step_run_id", "sop_skip_reason_review", ["step_run_id"])
    op.create_index("ix_sop_skip_reason_review_status", "sop_skip_reason_review", ["status"])
    op.create_index("ix_sop_skip_reason_review_org_id", "sop_skip_reason_review", ["org_id"])


def downgrade() -> None:
    op.drop_table("sop_skip_reason_review")
