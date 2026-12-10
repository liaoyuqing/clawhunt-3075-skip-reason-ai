"""评测集辅助：读 CSV、写步骤运行与编码表。"""
from __future__ import annotations

import csv
import os
import uuid
from pathlib import Path

from sqlalchemy.orm import Session

from app.models.sop import SopSkipReason, SopSkipReasonReview, SopStepRun

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "data" / "eval_skip_reason_150.csv"
CODES = ROOT / "data" / "skip_reason_codes.csv"


def read_codes() -> list[dict]:
    with CODES.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def read_dataset() -> list[dict]:
    with DATASET.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def seed_codes(session: Session, org_id, site_id) -> None:
    for row in read_codes():
        session.add(SopSkipReason(
            org_id=org_id, site_id=site_id, code=row["code"], name=row["name"],
            is_active=row["is_active"].strip() == "1", sort_order=int(row["sort_order"]),
        ))
    session.flush()


def seed_runs(session: Session, org_id, site_id, rows: list[dict]) -> dict[str, SopStepRun]:
    out: dict[str, SopStepRun] = {}
    for row in rows:
        run = SopStepRun(
            org_id=org_id, site_id=site_id, template_name=row["template_name"],
            step_name=row["step_name"], skip_reason_text=row["skip_reason_text"],
            skip_reason_code="other_with_text",
        )
        session.add(run)
        out[row.get("evaluation_id") or row.get("eval_id")] = run
    session.flush()
    return out


def reviews_by_run(session: Session, org_id) -> dict[uuid.UUID, SopSkipReasonReview]:
    from sqlalchemy import select

    rows = session.scalars(select(SopSkipReasonReview).where(SopSkipReasonReview.org_id == org_id)).all()
    return {r.step_run_id: r for r in rows}


def settings_for(threshold: float = 0.72):
    """测试用 Settings：数据库指向 TEST_DB_SCHEMA 指定的 schema，网关不配置（自动走接口桩）。"""
    from app.config import Settings

    return Settings.from_env({
        "DATABASE_URL": os.environ["DATABASE_URL"],
        "DB_SCHEMA": os.environ["DB_SCHEMA"],
        "SKIP_REASON_CONFIDENCE_THRESHOLD": str(threshold),
    })
