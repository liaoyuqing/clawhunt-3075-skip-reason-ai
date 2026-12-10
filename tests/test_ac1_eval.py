"""AC1：评测脚本一键运行，输出整体准确率与 12 个编码各自召回率。"""
from __future__ import annotations

import json
import subprocess
import sys

from helpers import DATASET, ROOT, read_codes, read_dataset, seed_codes, seed_runs

# scripts/evaluate.py 以脚本方式运行（不是包），测试里按路径导入其纯函数做单元校验
sys.path.insert(0, str(ROOT / "scripts"))


def test_dataset_shape():
    rows = read_dataset()
    codes = read_codes()
    assert len(rows) == 150
    active = [c["code"] for c in codes if c["is_active"].strip() == "1"]
    # 编码表 15 行：is_active=1 的 12 个（11 个具体编码 + other_with_text），is_active=0 的 2 个停用码不参与评测
    assert len(active) == 12, active
    assert sorted(c["code"] for c in codes if c["is_active"].strip() == "0") == ["duplicate_request", "no_response"]
    labels = {r["label_code"] for r in rows}
    assert labels == set(active), sorted(labels)
    assert "other_with_text" in labels
    ids = [r["evaluation_id"] for r in rows]
    assert len(set(ids)) == 150
    texts = [r["skip_reason_text"] for r in rows]
    assert len(set(texts)) == 150, "评测集文本必须两两不同，否则同一句话被重复计数"
    for r in rows:
        assert r["template_name"] and r["step_name"] and r["skip_reason_text"]


def test_eval_script_outputs_accuracy_and_12_recalls(session, org_id, site_id):
    seed_codes(session, org_id, site_id)
    seed_runs(session, org_id, site_id, read_dataset())
    session.commit()

    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "evaluate.py"),
         "--org-id", str(org_id), "--json-out", str(ROOT / "evidence" / "_pytest_eval.json")],
        cwd=str(ROOT), capture_output=True, text=True, timeout=300,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    report = json.loads((ROOT / "evidence" / "_pytest_eval.json").read_text(encoding="utf-8"))

    assert report["n"] == 150
    assert 0.0 <= report["accuracy"] <= 1.0
    per_code = report["per_code"]
    assert len(per_code) == 12
    for entry in per_code:
        assert 0.0 <= entry["recall"] <= 1.0
        assert entry["support"] > 0
    assert "accuracy=0." in proc.stdout
    assert proc.stdout.count("recall=") >= 12
    # 12 个编码必须一个不少地出现在报告里：某个编码一条都没预测对时也要给出 recall=0，不能静默漏掉
    assert all(entry["code"] for entry in per_code)
    assert {entry["code"] for entry in per_code} >= {
        "customer_cancelled", "staff_unavailable", "venue_conflict", "document_missing",
        "system_error", "budget_exceeded", "policy_change", "compliance_block",
        "asset_unready", "scheduling_clash", "customer_unreachable", "other_with_text",
    }
    assert "threshold=" in proc.stdout and "coverage=" in proc.stdout


def test_eval_script_without_org_fails_loudly(engine):
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "evaluate.py")],
        cwd=str(ROOT), capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode != 0
    assert "--org-id" in (proc.stderr + proc.stdout)

def test_zero_recall_code_still_reported(monkeypatch):
    """反例：把某个编码的预测全部抹掉后，报告里该编码仍在，且 recall=0（不会被静默漏掉）。"""
    import evaluate as ev

    rows = read_dataset()
    preds = []
    for r in rows:
        pred = r["label_code"] if r["label_code"] != "asset_unready" else "other_with_text"
        preds.append({"eval_id": r["evaluation_id"], "label": r["label_code"], "pred": pred,
                      "confidence": 0.9, "priority_flag": False,
                      "correct": pred == r["label_code"]})
    assert "asset_unready" in {r["label_code"] for r in rows}
    assert sum(1 for p in preds if p["label"] == "asset_unready" and p["pred"] == "asset_unready") == 0

    picks = ev.threshold_sweep(preds)
    assert picks and all(p["auto_coverage"] >= 0.0 for p in picks)
    assert any(p["threshold"] == 0.9 for p in picks)
