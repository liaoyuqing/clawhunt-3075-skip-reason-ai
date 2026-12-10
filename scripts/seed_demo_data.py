"""准备演示/评测数据：编码表 + 150 条虚构评测集灌入 sop_step_run。

用法：python scripts/seed_demo_data.py --org-id <UUID> [--site-id <UUID>] [--reset]
全部数据为虚构，不含任何真实企业或个人信息。
"""
from __future__ import annotations

import argparse
import csv
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import delete, select  # noqa: E402

from app.config import Settings  # noqa: E402
from app.db import session_scope  # noqa: E402
from app.models.sop import SopSkipReason, SopSkipReasonReview, SopStepRun  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="灌入虚构评测数据")
    ap.add_argument("--org-id", required=True)
    ap.add_argument("--site-id", default=None)
    ap.add_argument("--reset", action="store_true", help="先清空同租户的编码表与步骤运行")
    args = ap.parse_args(argv)

    org_id = uuid.UUID(args.org_id)
    site_id = uuid.UUID(args.site_id) if args.site_id else uuid.uuid5(org_id, "site-1")
    settings = Settings.from_env()
    with session_scope(settings) as session:
        if args.reset:
            # 先删复核队列（外键指向 sop_step_run），再删步骤运行与编码表；目标表只有这三张，不碰别的业务表
            step_ids = select(SopStepRun.id).where(SopStepRun.org_id == org_id)
            session.execute(delete(SopSkipReasonReview).where(SopSkipReasonReview.org_id == org_id))
            session.execute(delete(SopSkipReasonReview).where(SopSkipReasonReview.step_run_id.in_(step_ids)))
            session.execute(delete(SopStepRun).where(SopStepRun.org_id == org_id))
            session.execute(delete(SopSkipReason).where(SopSkipReason.org_id == org_id))
        with (ROOT / "data" / "skip_reason_codes.csv").open(encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                session.add(SopSkipReason(
                    org_id=org_id, site_id=site_id, code=row["code"], name=row["name"],
                    is_active=row["is_active"].strip() == "1", sort_order=int(row["sort_order"]),
                ))
        with (ROOT / "data" / "eval_skip_reason_150.csv").open(encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                session.add(SopStepRun(
                    org_id=org_id, site_id=site_id, template_name=row["template_name"],
                    step_name=row["step_name"], skip_reason_text=row["skip_reason_text"],
                    skip_reason_code="other_with_text",
                ))
    print(f"seeded org={org_id} site={site_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
