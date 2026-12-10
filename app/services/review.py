"""复核决定：accept / reject / edit。只有 accept（非回落值）与 edit 才回写 sop_step_run.skip_reason_code。"""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models.sop import SopSkipReasonReview, SopStepRun
from .classifier import utcnow
from .codes import FALLBACK_CODE, load_active_codes

DECISIONS = ("accept", "reject", "edit")


class ReviewError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


@dataclass
class DecisionResult:
    review_id: uuid.UUID
    status: str
    suggested_code: str
    final_code: str | None
    step_run_code_before: str
    step_run_code_after: str


def decide(session: Session, org_id: uuid.UUID, review_id: uuid.UUID, decision: str,
           reviewer_id: uuid.UUID, edited_code: str | None = None,
           note: str | None = None) -> DecisionResult:
    if decision not in DECISIONS:
        raise ReviewError(422, "invalid_decision", "decision 只能是 accept / reject / edit")
    review = session.scalars(
        select(SopSkipReasonReview).where(
            SopSkipReasonReview.id == review_id,
            SopSkipReasonReview.org_id == org_id,
            SopSkipReasonReview.deleted_at.is_(None),
        )
    ).first()
    if review is None:
        raise ReviewError(404, "review_not_found", "复核记录不存在或不属于本租户")
    if review.status in ("accepted", "edited"):
        raise ReviewError(409, "already_decided", "该建议已有终态结论")
    step_run = session.get(SopStepRun, review.step_run_id)
    if step_run is None or step_run.deleted_at is not None:
        raise ReviewError(404, "step_run_not_found", "关联步骤运行不存在")
    before = step_run.skip_reason_code

    if decision == "edit":
        active = {e.code for e in load_active_codes(session, org_id)}
        code = (edited_code or "").strip()
        if code not in active:
            raise ReviewError(422, "code_not_in_whitelist", "修订编码必须属于 is_active 的 sop_skip_reason 编码")
        review.edited_code = code
        review.final_code = code
        step_run.skip_reason_code = code
        review.status = "edited"
    elif decision == "accept":
        review.final_code = review.suggested_code
        if review.suggested_code != FALLBACK_CODE:
            step_run.skip_reason_code = review.suggested_code
        review.status = "accepted"
    else:
        review.final_code = None
        review.status = "rejected"

    review.reviewer_id = reviewer_id
    review.reviewed_at = utcnow()
    review.review_note = note
    review.updated_at = utcnow()
    session.flush()
    return DecisionResult(
        review_id=review.id,
        status=review.status,
        suggested_code=review.suggested_code,
        final_code=review.final_code,
        step_run_code_before=before,
        step_run_code_after=step_run.skip_reason_code,
    )
