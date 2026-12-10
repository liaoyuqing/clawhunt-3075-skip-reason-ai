"""复核队列接口。"""
from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..deps import get_db, get_org_id, get_reviewer_id
from ..models.sop import SopSkipReasonReview
from ..services.review import ReviewError, decide

router = APIRouter(prefix="/api/sop-review", tags=["sop-review"])


class DecisionIn(BaseModel):
    decision: str = Field(description="accept / reject / edit")
    edited_code: str | None = None
    note: str | None = None


def _review_json(rv: SopSkipReasonReview) -> dict:
    return {
        "id": str(rv.id),
        "step_run_id": str(rv.step_run_id),
        "suggested_code": rv.suggested_code,
        "confidence": float(rv.confidence),
        "rationale": rv.rationale,
        "status": rv.status,
        "priority_flag": rv.priority_flag,
        "priority_label": "需重点复核" if rv.priority_flag else None,
        "edited_code": rv.edited_code,
        "final_code": rv.final_code,
        "reviewer_id": str(rv.reviewer_id) if rv.reviewer_id else None,
        "reviewed_at": rv.reviewed_at.isoformat() if isinstance(rv.reviewed_at, datetime) else None,
    }


@router.get("/skip-reason-reviews")
def list_reviews(status: str | None = Query(default=None),
                 priority_only: bool = Query(default=False),
                 limit: int = Query(default=50, ge=1, le=200),
                 session: Session = Depends(get_db),
                 org_id: uuid.UUID = Depends(get_org_id)) -> list[dict]:
    stmt = select(SopSkipReasonReview).where(
        SopSkipReasonReview.org_id == org_id, SopSkipReasonReview.deleted_at.is_(None)
    )
    if status:
        stmt = stmt.where(SopSkipReasonReview.status == status)
    if priority_only:
        stmt = stmt.where(SopSkipReasonReview.priority_flag.is_(True))
    rows = session.scalars(stmt.order_by(SopSkipReasonReview.created_at).limit(limit))
    return [_review_json(rv) for rv in rows]


@router.post("/skip-reason-reviews/{review_id}/decision")
def post_decision(review_id: uuid.UUID,
                  body: DecisionIn,
                  session: Session = Depends(get_db),
                  org_id: uuid.UUID = Depends(get_org_id),
                  reviewer_id: uuid.UUID = Depends(get_reviewer_id)):
    try:
        result = decide(session, org_id, review_id, body.decision, reviewer_id,
                        edited_code=body.edited_code, note=body.note)
        session.commit()
    except ReviewError as exc:
        session.rollback()
        return JSONResponse(status_code=exc.status_code,
                            content={"code": exc.code, "detail": exc.message})
    return {
        "id": str(result.review_id),
        "status": result.status,
        "suggested_code": result.suggested_code,
        "final_code": result.final_code,
        "step_run_code_before": result.step_run_code_before,
        "step_run_code_after": result.step_run_code_after,
    }
