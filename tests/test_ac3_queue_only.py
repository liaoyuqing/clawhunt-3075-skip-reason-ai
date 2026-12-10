"""AC3：批处理只写 sop_skip_reason_review；decision=accept 之前 sop_step_run.skip_reason_code 不变。

实现：连接上挂 before_cursor_execute 审计钩子，记录批处理期间所有语句及受影响表，
再用反例（故意让批处理多写一句 UPDATE sop_step_run）证明该断言真的会失败。
"""
from __future__ import annotations

import re
import uuid

from sqlalchemy import event, select, text

from app.models.sop import SopSkipReasonReview, SopStepRun
from app.services import classifier
from app.services.classifier import run_batch
from app.services.gateway import GatewayResponse
from app.services.review import decide
from helpers import read_dataset, seed_codes, seed_runs, settings_for
from test_ac2_whitelist import ALWAYS_CANCEL as _ALWAYS_CANCEL


class StatementAudit:
    def __init__(self, engine):
        self.engine = engine
        self.events: list[tuple[str, str, str]] = []
        event.listen(engine, "before_cursor_execute", self._on_execute)

    def _on_execute(self, conn, cursor, statement, parameters, context, executemany):
        self.events.append((statement.strip().split()[0].upper(), statement, str(parameters)))

    def stop(self):
        event.remove(self.engine, "before_cursor_execute", self._on_execute)

    def touched_tables(self) -> set[str]:
        tables: set[str] = set()
        for verb, stmt, _ in self.events:
            if verb not in ("INSERT", "UPDATE", "DELETE"):
                continue
            m = re.search(r"(?:INTO|UPDATE|FROM)\s+\"?([a-z_0-9]+)\"?", stmt, flags=re.IGNORECASE)
            if m:
                tables.add(m.group(1).lower())
        return tables


class RecordingGateway:
    provider = "recording"
    stub = False

    def complete(self, req):
        return GatewayResponse(raw_text=_ALWAYS_CANCEL, provider=self.provider)


def _own_review(session, org_id):
    """只取本用例租户的复核记录：库是跨用例复用的，不带 org_id 的 .first() 会拿到别的租户数据。"""
    return session.scalars(
        select(SopSkipReasonReview).where(SopSkipReasonReview.org_id == org_id)
    ).first()


def _setup(session, org_id, site_id, rows=None):
    seed_codes(session, org_id, site_id)
    runs = seed_runs(session, org_id, site_id, rows or read_dataset()[:25])
    session.commit()
    return runs


def test_batch_only_writes_review_queue(session, engine, org_id, site_id):
    runs = _setup(session, org_id, site_id)
    before = {r.id: r.skip_reason_code for r in session.scalars(select(SopStepRun)).all()}

    audit = StatementAudit(engine)
    try:
        result = run_batch(session, org_id, settings_for(), gateway=RecordingGateway())
        session.commit()
    finally:
        audit.stop()

    assert result.queued == len(runs) == 25
    assert audit.touched_tables() == {"sop_skip_reason_review"}, audit.touched_tables()
    writes = [e for e in audit.events if e[0] in ("INSERT", "UPDATE", "DELETE")]
    assert all("sop_skip_reason_review" in e[1] for e in writes)
    assert all(verb != "UPDATE" for verb, _, _ in writes)

    session.expire_all()
    after = {r.id: r.skip_reason_code for r in session.scalars(select(SopStepRun)).all()}
    assert after == before
    assert set(after.values()) == {"other_with_text"}

    reviews = session.scalars(
        select(SopSkipReasonReview).where(SopSkipReasonReview.org_id == org_id)
    ).all()
    assert len(reviews) == 25
    assert {r.status for r in reviews} == {"pending"}


def test_step_run_unchanged_until_accept_then_written(session, engine, org_id, site_id):
    runs = _setup(session, org_id, site_id)
    run = next(iter(runs.values()))
    reviewer = uuid.uuid4()
    run_id = run.id

    run_batch(session, org_id, settings_for(), gateway=RecordingGateway())
    session.commit()

    session.expire_all()
    assert session.get(SopStepRun, run_id).skip_reason_code == "other_with_text"

    review = session.scalars(
        select(SopSkipReasonReview).where(SopSkipReasonReview.step_run_id == run_id)
    ).one()
    assert review.status == "pending"
    assert review.suggested_code == "customer_cancelled"
    assert review.reviewer_id is None and review.reviewed_at is None

    result = decide(session, org_id, review.id, "accept", reviewer,
                    note="与原文一致")
    session.commit()
    assert result.step_run_code_before == "other_with_text"
    assert result.step_run_code_after == "customer_cancelled"
    session.expire_all()
    assert session.get(SopStepRun, run_id).skip_reason_code == "customer_cancelled"


def test_reject_never_writes_step_run(session, engine, org_id, site_id):
    runs = _setup(session, org_id, site_id)
    run_id = next(iter(runs.values())).id
    run_batch(session, org_id, settings_for(), gateway=RecordingGateway())
    session.commit()
    session.expire_all()
    review = _own_review(session, org_id)
    decide(session, org_id, review.id, "reject", uuid.uuid4())
    session.commit()
    session.expire_all()
    assert review.status == "rejected"
    assert review.final_code is None
    assert session.get(SopStepRun, run_id).skip_reason_code == "other_with_text"


def test_edit_writes_chosen_code_only_after_decision(session, engine, org_id, site_id):
    runs = _setup(session, org_id, site_id)
    run_id = next(iter(runs.values())).id
    run_batch(session, org_id, settings_for(), gateway=RecordingGateway())
    session.commit()
    session.expire_all()
    review = _own_review(session, org_id)
    result = decide(session, org_id, review.id, "edit", uuid.uuid4(), edited_code="venue_conflict")
    session.commit()
    session.expire_all()
    assert result.status == "edited"
    assert result.step_run_code_before == "other_with_text"
    assert result.step_run_code_after == "venue_conflict"
    # 同租户里 created_at 相同的运行可能被 .first() 挑中，因此用 rec.step_run_id 精确定位
    rec = session.get(SopSkipReasonReview, review.id)
    assert session.get(SopStepRun, rec.step_run_id).skip_reason_code == "venue_conflict"
    assert rec.final_code == "venue_conflict"


def test_counterexample_batch_touching_step_run_is_detected(session, engine, org_id, site_id, monkeypatch):
    """反例：模拟实现被改坏——批处理顺手 UPDATE 了 sop_step_run。审计必须报出来且状态被改动。"""
    runs = _setup(session, org_id, site_id)
    before = {r.id: r.skip_reason_code for r in session.scalars(select(SopStepRun)).all()}

    original = classifier.run_batch

    def broken_batch(session_, org_id_, settings_, gateway=None, limit=None):
        res = original(session_, org_id_, settings_, gateway=gateway, limit=limit)
        for run in session_.scalars(select(SopStepRun)).all():
            run.skip_reason_code = "customer_cancelled"
        return res

    audit = StatementAudit(engine)
    try:
        broken_batch(session, org_id, settings_for(), gateway=RecordingGateway())
        session.commit()
    finally:
        audit.stop()

    assert "sop_step_run" in audit.touched_tables()
    session.expire_all()
    after = {r.id: r.skip_reason_code for r in session.scalars(select(SopStepRun)).all()}
    assert after != before


def test_no_money_fields_touched(session, engine, org_id, site_id):
    _setup(session, org_id, site_id)
    audit = StatementAudit(engine)
    try:
        run_batch(session, org_id, settings_for(), gateway=RecordingGateway())
        session.commit()
    finally:
        audit.stop()
    # 只看 SQL 语句本身（参数里是 UUID，盲搜字符串会被 xxxxxfee 这类 UUID 误伤）
    sql_only = " ".join(e[1].lower() for e in audit.events)
    for needle in ("amount", "price", "total_cents", " fee", "currency"):
        assert needle not in sql_only, needle