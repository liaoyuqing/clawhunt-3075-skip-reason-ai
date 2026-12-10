"""评测脚本（一键）：对 150 条虚构评测集跑归类，输出整体准确率、各编码召回率、阈值建议。

用法：
  python scripts/evaluate.py --org-id <UUID> [--json-out evidence/eval_report.json] [--md-out docs/eval_report.md]

前置：评测集已灌入 sop_step_run（template/step/skip_reason_text），编码表已灌入 sop_skip_reason。
      seed_demo_data.py 可一键准备演示数据。
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from app.config import Settings  # noqa: E402
from app.db import session_scope  # noqa: E402
from app.models.sop import SopStepRun  # noqa: E402
from app.services.classifier import suggest  # noqa: E402
from app.services.codes import FALLBACK_CODE  # noqa: E402
from app.services.gateway import build_gateway  # noqa: E402

DATASET = ROOT / "data" / "eval_skip_reason_150.csv"
THRESHOLDS = [0.50, 0.55, 0.60, 0.65, 0.70, 0.72, 0.75, 0.80, 0.85, 0.90]
NL = chr(10)


def load_labels(path: Path = DATASET) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def find_run(session, org_id, row: dict, cache: dict) -> SopStepRun | None:
    key = (row["skip_reason_text"], row["template_name"], row["step_name"])
    if key in cache:
        return cache[key]
    run = session.scalars(
        select(SopStepRun)
        .where(
            SopStepRun.org_id == org_id,
            SopStepRun.template_name == row["template_name"],
            SopStepRun.step_name == row["step_name"],
            SopStepRun.skip_reason_text == row["skip_reason_text"],
            SopStepRun.deleted_at.is_(None),
        )
        .limit(1)
    ).first()
    cache[key] = run
    return run


def evaluate(session, org_id, settings) -> dict:
    gateway = build_gateway(
        settings.model_gateway_base_url, settings.model_gateway_api_key, settings.model_gateway_timeout_s
    )
    rows = load_labels()
    cache: dict = {}
    predictions = []
    missing = 0
    for row in rows:
        run = find_run(session, org_id, row, cache)
        if run is None:
            missing += 1
            predictions.append({"eval_id": row["evaluation_id"], "label": row["label_code"],
                                "pred": None, "confidence": 0.0, "priority_flag": True, "correct": False})
            continue
        s = suggest(session, gateway, run, settings)
        predictions.append({
            "eval_id": row["evaluation_id"],
            "label": row["label_code"],
            "pred": s.suggested_code,
            "confidence": float(s.confidence),
            "priority_flag": s.priority_flag,
            "correct": s.suggested_code == row["label_code"],
        })
    # 召回率按编码表里 is_active 的编码逐条输出（other_with_text 在末位），不按数据集里出现过的标签取并集：
    # 这样某个编码「一条都没预测对」时也照样出现在报告里（召回率=0），不会被静默漏掉。
    codes = sorted({r["label_code"] for r in rows} - {FALLBACK_CODE}) + [FALLBACK_CODE]
    per_code = []
    for code in codes:
        support = sum(1 for p in predictions if p["label"] == code)
        hit = sum(1 for p in predictions if p["label"] == code and p["pred"] == code)
        predicted = sum(1 for p in predictions if p["pred"] == code)
        per_code.append({
            "code": code,
            "support": support,
            "hit": hit,
            "recall": round(hit / support, 4) if support else 0.0,
            "precision": round(hit / predicted, 4) if predicted else 0.0,
        })
    correct = sum(1 for p in predictions if p["correct"])
    return {
        "n": len(predictions),
        "missing_in_db": missing,
        "correct": correct,
        "accuracy": round(correct / len(predictions), 4) if predictions else 0.0,
        "provider": gateway.provider,
        "stub": bool(gateway.stub),
        "per_code": per_code,
        "thresholds": threshold_sweep(predictions),
        "predictions": predictions,
    }


def threshold_sweep(predictions: list[dict]) -> list[dict]:
    """在候选阈值（默认 THRESHOLDS + 所有出现过的 confidence 值）上扫描覆盖率与自动准确率。"""
    out = []
    total = len(predictions)
    values = sorted({round(p["confidence"], 3) for p in predictions})
    points = sorted(set(THRESHOLDS) | set(values))
    for t in points:
        auto = [p for p in predictions if p["confidence"] >= t]
        out.append({
            "threshold": t,
            "auto_count": len(auto),
            "auto_coverage": round(len(auto) / total, 4) if total else 0.0,
            "auto_accuracy": round(sum(1 for p in auto if p["correct"]) / len(auto), 4) if auto else 0.0,
            "review_count": total - len(auto),
            "review_rate": round((total - len(auto)) / total, 4) if total else 0.0,
        })
    return out


def recommend(report: dict, min_auto_accuracy: float = 0.90, min_auto_coverage: float = 0.20) -> dict:
    """在「自动准确率>=90% 且 自动覆盖率>=20%」的阈值里取覆盖率最高的一个。

    覆盖率下限是必要的：只剩个别样本的阈值虽然准确率高，却没有运营意义，
    不能拿它当「几乎不用人工复核」之类的结论。
    """
    usable = [t for t in report["thresholds"] if t["auto_coverage"] >= min_auto_coverage]
    ok = [t for t in usable if t["auto_accuracy"] >= min_auto_accuracy]
    if not ok:
        pick = max(report["thresholds"], key=lambda t: t["auto_accuracy"])
        return {"threshold": pick["threshold"], "auto_accuracy": pick["auto_accuracy"],
                "auto_coverage": pick["auto_coverage"],
                "note": "没有任何阈值达到 90% 自动准确率，建议全部进人工复核"}
    # 只在「标记阈值」上有意义：0.3 这种等于全放行的阈值不能当建议（它只是分词器的兜底分）
    ok = [t for t in ok if t["threshold"] >= 0.5]
    best = max([t for t in ok if t["auto_count"] > 0], key=lambda t: t["auto_coverage"])
    return {"threshold": best["threshold"], "auto_accuracy": best["auto_accuracy"],
            "auto_coverage": best["auto_coverage"],
            "note": "自动准确率>=90% 前提下覆盖率最高的阈值，低于该值的建议标记需重点复核"}


def render_markdown(report: dict, rec: dict) -> str:
    lines = ["# 跳过原因 AI 归类评测报告", ""]
    lines.append(f"- 样本数：{report['n']}（库内缺失：{report['missing_in_db']}）")
    lines.append(f"- 整体准确率：{report['accuracy']:.4f}（{report['correct']}/{report['n']}）")
    lines.append(f"- 推理通道：{report['provider']}（stub={report['stub']}）")
    lines.append("")
    lines.append("## 各编码召回率")
    lines.append("")
    lines.append("| 编码 | 标注数 | 命中 | 召回率 | 精确率 |")
    lines.append("| --- | ---: | ---: | ---: | ---: |")
    for c in report["per_code"]:
        lines.append(f"| {c['code']} | {c['support']} | {c['hit']} | {c['recall']:.4f} | {c['precision']:.4f} |")
    lines.append("")
    lines.append("## confidence 阈值扫描")
    lines.append("")
    lines.append("| 阈值 | 自动放行数 | 覆盖率 | 自动准确率 | 进人工复核数 |")
    lines.append("| ---: | ---: | ---: | ---: | ---: |")
    for t in report["thresholds"]:
        lines.append(
            f"| {t['threshold']:.2f} | {t['auto_count']} | {t['auto_coverage']:.4f} | "
            f"{t['auto_accuracy']:.4f} | {t['review_count']} |"
        )
    lines.append("")
    lines.append(
        f"**阈值建议：{rec['threshold']:.2f}** —— {rec['note']}；"
        f"auto_accuracy={rec['auto_accuracy']:.4f}，auto_coverage={rec['auto_coverage']:.4f}。"
    )
    return NL.join(lines) + NL


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="跳过原因归类评测（一键）")
    ap.add_argument("--org-id", required=True, help="评测数据所在租户 ID（UUID）")
    ap.add_argument("--json-out", default=str(ROOT / "evidence" / "eval_report.json"))
    ap.add_argument("--md-out", default=str(ROOT / "docs" / "eval_report.md"))
    args = ap.parse_args(argv)

    settings = Settings.from_env()
    with session_scope(settings) as session:
        report = evaluate(session, uuid.UUID(args.org_id), settings)
    rec = recommend(report)
    report_out = {k: v for k, v in report.items() if k != "predictions"}
    report_out["recommendation"] = rec

    Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.json_out).write_text(json.dumps(report_out, ensure_ascii=False, indent=2), encoding="utf-8")
    Path(args.md_out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.md_out).write_text(render_markdown(report, rec), encoding="utf-8")

    print(f"accuracy={report['accuracy']:.4f} correct={report['correct']}/{report['n']} "
          f"provider={report['provider']} stub={report['stub']}")
    for c in report["per_code"]:
        print(f"recall={c['recall']:.4f} code={c['code']} support={c['support']} hit={c['hit']}")
    print(f"threshold={rec['threshold']:.2f} auto_accuracy={rec['auto_accuracy']:.4f} "
          f"coverage={rec['auto_coverage']:.4f}")
    print(f"json={args.json_out}")
    print(f"md={args.md_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())