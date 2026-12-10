"""生成 evidence/*.log：把复跑命令的真实输出原样落盘（正文里的数字都能在这里对上）。

用法（在仓库根目录）：
  python docs/make_logs.py
环境变量与 tests/conftest.py 完全一致：DATABASE_URL / TEST_DATABASE_URL / DB_SCHEMA / TEST_DB_SCHEMA。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence"


def _run(name: str, argv: list[str], env: dict[str, str]) -> int:
    proc = subprocess.run(argv, cwd=str(ROOT), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=env)
    body = (proc.stdout or "") + (proc.stderr or "")
    head = ["$ " + " ".join(argv[1:]) if len(argv) > 1 else "", "exit=" + str(proc.returncode), ""]
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / name).write_text("\n".join(head) + body, encoding="utf-8")
    print(name, "exit=" + str(proc.returncode), "lines=" + str(len(body.splitlines())))
    return proc.returncode


def main() -> int:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env.setdefault("DB_SCHEMA", "c3075_logs")
    env.setdefault("TEST_DB_SCHEMA", "c3075_logs")
    if "DATABASE_URL" not in env:
        raise SystemExit("缺少 DATABASE_URL")
    py = sys.executable
    org = "2f6a5a55-1111-4a2b-9d6c-000000307500"
    rc = 0
    rc |= _run("pytest.log", [py, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rA"], env)
    rc |= _run("migrate.log", [py, "scripts/migrate.py"], env)
    rc |= _run("seed_demo_data.log",
               [py, "scripts/seed_demo_data.py", "--org-id", org, "--reset"], env)
    # dry-run 放在正式批处理之前：它不写库，先证明“预览不落库”，再做真实排队
    rc |= _run("batch_classify_dry_run.log",
               [py, "scripts/batch_classify.py", "--org-id", org, "--limit", "5", "--dry-run"], env)
    rc |= _run("batch_classify.log",
               [py, "scripts/batch_classify.py", "--org-id", org, "--limit", "200"], env)
    rc |= _run("evaluate.log",
               [py, "scripts/evaluate.py", "--org-id", org,
                "--json-out", "evidence/eval_report.json", "--md-out", "docs/eval_report.md"], env)
    rc |= _run("ac4_grep.log", [py, "docs/ac4_scan.py"], env)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
