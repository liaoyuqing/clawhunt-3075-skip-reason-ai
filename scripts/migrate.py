"""统一入口：建表 + 可选灌演示数据（schema 取 DB_SCHEMA，不写死）。

用法：
  python scripts/migrate.py                    # 只 upgrade 到 head
  python scripts/migrate.py --org-id <UUID> --seed   # 建表并灌入 150 条虚构评测数据
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402

from app.config import Settings  # noqa: E402


def upgrade() -> None:
    settings = Settings.from_env()
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "head")
    print("migrated schema=" + settings.db_schema)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="建表 / 灌演示数据")
    ap.add_argument("--org-id", default=None)
    ap.add_argument("--site-id", default=None)
    ap.add_argument("--seed", action="store_true")
    args = ap.parse_args(argv)
    upgrade()
    if args.seed:
        if not args.org_id:
            print("--seed 需要同时给 --org-id", file=sys.stderr)
            return 2
        argv2 = [sys.executable, str(ROOT / "scripts" / "seed_demo_data.py"),
                 "--org-id", args.org_id, "--reset"]
        if args.site_id:
            argv2 += ["--site-id", args.site_id]
        return subprocess.run(argv2, cwd=str(ROOT)).returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())