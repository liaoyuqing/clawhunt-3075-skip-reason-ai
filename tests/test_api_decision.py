"""接口层：POST /api/sop-review/skip-reason-reviews/{id}/decision。"""
from __future__ import annotations

import socket
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import app
from app.models.sop import SopSkipReasonReview, SopStepRun
from app.services.classifier import run_batch
from helpers import seed_codes, seed_runs, settings_for
from test_ac2_whitelist import FakeGateway


def _client(org_id, reviewer_id=None):
    # 本机 Windows 的 WSAENOBUFS（端口/缓冲耗尽）会让 TestClient 偶发连不上：
    # 这里显式探测，环境不可用时 skip 并打出原因，避免把环境故障伪装成业务失败。
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
    except OSError as exc:
        pytest.skip(f"本机套接字不可用，跳过 HTTP 用例：{exc}")
    headers = {"X-Org-Id": str(org_id)}
    if reviewer_id:
        headers["X-Reviewer-Id"] = str(reviewer_id)
    return TestClient(app, headers=headers)


def _prepare(session, org_id, site_id, n=2):
    seed_codes(session, org_id, site_id)
    rows = [
        {"eval_id": "e1", "template_name": "会员到访接待", "step_name": "到访确认",
         "skip_reason_text": "客户临时取消到访", "label_code": "customer_cancelled"},
        {"eval_id": "e2", "template_name": "会籍续签跟进", "step_name": "电话回访",
         "skip_reason_text": "人手不足当天排不开", "label_code": "staff_unavailable"},
    ][:n]
    runs = seed_runs(session, org_id, site_id, rows)
    session.commit()
    gw = FakeGateway('{"suggested_code": "customer_cancelled", "confidence": 0.91, "rationale": "原文写明客户取消"}')
    run_batch(session, org_id, settings_for(), gateway=gw)
    session.commit()
    return runs


def test_accept_via_http_writes_code_after_decision(session, org_id, site_id):
    runs = _prepare(session, org_id, site_id)
    run_id = runs["e1"].id
    reviewer = uuid.uuid4()
    client = _client(org_id, reviewer)

    session.expire_all()
    assert session.get(SopStepRun, run_id).skip_reason_code == "other_with_text"
    listing = client.get("/api/sop-review/skip-reason-reviews", params={"status": "pending"})
    assert listing.status_code == 200
    items = listing.json()
    assert len(items) == 2
    review_id = next(i["id"] for i in items if i["step_run_id"] == str(run_id))

    resp = client.post(f"/api/sop-review/skip-reason-reviews/{review_id}/decision",
                       json={"decision": "accept", "note": "核对原文一致"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "accepted"
    assert body["step_run_code_before"] == "other_with_text"
    assert body["step_run_code_after"] == "customer_cancelled"
    session.expire_all()
    assert session.get(SopStepRun, run_id).skip_reason_code == "customer_cancelled"
    review = session.get(SopSkipReasonReview, uuid.UUID(review_id))
    assert review.reviewer_id == reviewer and review.reviewed_at is not None


def test_reject_via_http_keeps_step_run(session, org_id, site_id):
    runs = _prepare(session, org_id, site_id)
    run_id = runs["e1"].id
    client = _client(org_id, uuid.uuid4())
    review = session.scalars(select(SopSkipReasonReview).where(SopSkipReasonReview.step_run_id == run_id)).one()
    resp = client.post(f"/api/sop-review/skip-reason-reviews/{review.id}/decision", json={"decision": "reject"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "rejected"
    session.expire_all()
    assert session.get(SopStepRun, run_id).skip_reason_code == "other_with_text"


def test_edit_via_http_requires_active_code(session, org_id, site_id):
    runs = _prepare(session, org_id, site_id)
    client = _client(org_id, uuid.uuid4())
    review = session.scalars(select(SopSkipReasonReview).where(SopSkipReasonReview.org_id == org_id)).first()
    bad = client.post(f"/api/sop-review/skip-reason-reviews/{review.id}/decision",
                      json={"decision": "edit", "edited_code": "not_a_code"})
    assert bad.status_code == 422
    assert bad.json()["code"] == "code_not_in_whitelist"
    ok = client.post(f"/api/sop-review/skip-reason-reviews/{review.id}/decision",
                     json={"decision": "edit", "edited_code": "venue_conflict"})
    assert ok.status_code == 200
    assert ok.json()["step_run_code_after"] == "venue_conflict"


def test_invalid_decision_and_double_decide(session, org_id, site_id):
    _prepare(session, org_id, site_id)
    client = _client(org_id, uuid.uuid4())
    review = session.scalars(select(SopSkipReasonReview).where(SopSkipReasonReview.org_id == org_id)).first()
    assert client.post(f"/api/sop-review/skip-reason-reviews/{review.id}/decision",
                       json={"decision": "maybe"}).status_code == 422
    assert client.post(f"/api/sop-review/skip-reason-reviews/{review.id}/decision",
                       json={"decision": "accept"}).status_code == 200
    dup = client.post(f"/api/sop-review/skip-reason-reviews/{review.id}/decision", json={"decision": "accept"})
    assert dup.status_code == 409
    assert dup.json()["code"] == "already_decided"


def test_review_from_other_org_is_invisible(session, org_id, site_id):
    _prepare(session, org_id, site_id)
    review = session.scalars(select(SopSkipReasonReview).where(SopSkipReasonReview.org_id == org_id)).first()
    other = _client(uuid.uuid4(), uuid.uuid4())
    assert other.get("/api/sop-review/skip-reason-reviews").json() == []
    resp = other.post(f"/api/sop-review/skip-reason-reviews/{review.id}/decision", json={"decision": "accept"})
    assert resp.status_code == 404
    assert resp.json()["code"] == "review_not_found"


def test_priority_flag_marks_low_confidence(session, org_id, site_id):
    seed_codes(session, org_id, site_id)
    runs = seed_runs(session, org_id, site_id, [
        {"eval_id": "e1", "template_name": "T", "step_name": "S", "skip_reason_text": "x"},
    ])
    session.commit()
    low = FakeGateway('{"suggested_code": "venue_conflict", "confidence": 0.31, "rationale": "证据弱"}')
    run_batch(session, org_id, settings_for(threshold=0.72), gateway=low)
    session.commit()
    client = _client(org_id, uuid.uuid4())
    items = client.get("/api/sop-review/skip-reason-reviews", params={"priority_only": "true"}).json()
    assert len(items) == 1
    assert items[0]["priority_flag"] is True
    assert items[0]["priority_label"] == "需重点复核"
    assert items[0]["step_run_id"] == str(runs["e1"].id)
