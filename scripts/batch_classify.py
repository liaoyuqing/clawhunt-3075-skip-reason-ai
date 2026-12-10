"""批处理脚本：把 other_with_text 的步骤运行做 AI 归类，只写 sop_skip_reason_review。

用法：
  python scripts/batch_classify.py --org-id <UUID> [--limit 200] [--dry-run]
环境变量：DATABASE_URL / DB_SCHEMA / MODEL_GATEWAY_BASE_URL / MODEL_GATEWAY_API_KEY
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import event  # noqa: E402

from app.config import Settings  # noqa: E402
from app.db import session_scope  # noqa: E402
from app.services.classifier import run_batch  # noqa: E402

WRITE_TABLE = "sop_skip_reason_review"


def _audit_hook(conn, cursor, statement, parameters, context, executemany):
    verb = statement.strip().split()[0].upper() if statement.strip() else ""
    if verb in ("INSERT", "UPDATE", "DELETE") and WRITE_TABLE not in statement:
        raise RuntimeError("批处理越界写表被拦截：" + statement[:200])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="跳过原因 AI 归类批处理（只写复核队列）")
    ap.add_argument("--org-id", required=True, help="租户 ID（UUID），必填，避免跨租户误跑")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    settings = Settings.from_env()
    org_id = uuid.UUID(args.org_id)
    with session_scope(settings) as session:
        bind = session.get_bind()
        if not args.dry_run:
            event.listen(bind, "before_cursor_execute", _audit_hook)
        result = run_batch(session, org_id, settings, limit=args.limit)
        if args.dry_run:
            session.rollback()
    print(json.dumps(result.as_json(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
