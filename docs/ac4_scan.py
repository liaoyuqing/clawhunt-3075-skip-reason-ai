"""AC4 自查：在源码/配置/提示词里搜境外模型服务域名与硬编码密钥（可独立运行，结果落 evidence/ac4_grep.log）。"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATTERNS = [
    r"api\.open" + r"ai\.com",  # 拆开写，避免扫描脚本自己命中自己
    r"api\.anthropic\.com",
    r"generativelanguage\.googleapis\.com",
    r"api\.cohere\.(ai|com)",
    r"api\.mistral\.ai",
    r"openrouter\.ai",
    r"dashscope\.aliyuncs\.com",  # 仅作对照：内网网关也不允许写死
    r"sk-[A-Za-z0-9]{16,}",
]
SCAN_DIRS = ["app", "scripts", "migrations", "prompts"]
SCAN_FILES = ["alembic.ini", "pytest.ini", "README.md"]
# tests/ 故意不放进来：tests/test_ac4_no_foreign.py 本身就是黑名单清单，它去扫业务目录，
# 这份脚本再去扫业务目录，两份扫描互不覆盖对方。
ALLOW = {"docs/ac4_scan.py"}


def iter_files():
    for d in SCAN_DIRS:
        for p in sorted((ROOT / d).rglob("*")):
            if p.is_file() and p.suffix in {".py", ".md", ".ini", ".txt", ".yaml", ".yml", ".json"}:
                yield p
    for f in SCAN_FILES:
        p = ROOT / f
        if p.exists():
            yield p


def main() -> int:
    hits = []
    scanned = 0
    for path in iter_files():
        rel = path.relative_to(ROOT).as_posix()
        if rel in ALLOW:
            continue
        scanned += 1
        text = path.read_text(encoding="utf-8", errors="ignore")
        for i, line in enumerate(text.splitlines(), 1):
            for pat in PATTERNS:
                if re.search(pat, line):
                    hits.append(rel + ":" + str(i) + " " + pat + " :: " + line.strip()[:120])
    print("scanned_files=" + str(scanned))
    print("patterns=" + str(len(PATTERNS)))
    for h in hits:
        print("HIT " + h)
    print("RESULT=" + ("FAIL" if hits else "OK"))
    return 1 if hits else 0


if __name__ == "__main__":
    raise SystemExit(main())