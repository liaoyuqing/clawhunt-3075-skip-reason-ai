"""AC2：模型返回不在编码表内的 code 时，入库值为 other_with_text。"""
from __future__ import annotations

import json
from decimal import Decimal

from sqlalchemy import select

from app.models.sop import SopSkipReasonReview
from app.services import classifier
from app.services.codes import load_active_codes, normalize_code
from app.services.classifier import render_prompt, suggest
from app.services.gateway import GatewayRequest, GatewayResponse, parse_ai_json
from helpers import read_codes, seed_codes, settings_for


ALWAYS_CANCEL = json.dumps({"suggested_code": "customer_cancelled", "confidence": 0.9, "rationale": "原文写明客户取消"}, ensure_ascii=False)


class FakeGateway:
    provider = "fake"
    stub = False

    def __init__(self, raw: str, provider: str = "fake"):
        self.raw = raw
        self.provider = provider
        self.seen: list[GatewayRequest] = []

    def complete(self, req: GatewayRequest) -> GatewayResponse:
        self.seen.append(req)
        return GatewayResponse(raw_text=self.raw, provider=self.provider)


def _run(session, org_id, site_id, text="客户临时取消到访：合作方当天有事"):
    from app.models.sop import SopStepRun

    run = SopStepRun(org_id=org_id, site_id=site_id, template_name="会员到访接待",
                     step_name="到访确认", skip_reason_text=text, skip_reason_code="other_with_text")
    session.add(run)
    session.flush()
    return run


def test_unknown_code_is_stored_as_other_with_text(session, org_id, site_id):
    seed_codes(session, org_id, site_id)
    run = _run(session, org_id, site_id)
    gw = FakeGateway('{"suggested_code": "made_up_code", "confidence": 0.88, "rationale": "模型自造编码"}')
    s = suggest(session, gw, run, settings_for())
    assert s.suggested_code == "other_with_text"
    assert s.whitelisted is False
    assert s.confidence == Decimal("0.880")
    assert s.rationale == "模型自造编码"

    session.add(SopSkipReasonReview(org_id=org_id, site_id=site_id, step_run_id=run.id,
                                    suggested_code=s.suggested_code, confidence=s.confidence,
                                    rationale=s.rationale, status="pending"))
    session.flush()
    session.expire_all()
    stored = session.scalars(select(SopSkipReasonReview).where(SopSkipReasonReview.step_run_id == run.id)).one()
    assert stored.suggested_code == "other_with_text"


def test_inactive_code_is_stored_as_other_with_text(session, org_id, site_id):
    seed_codes(session, org_id, site_id)
    run = _run(session, org_id, site_id)
    # duplicate_request 在编码表内但 is_active=0
    gw = FakeGateway('{"suggested_code": "duplicate_request", "confidence": 0.9, "rationale": "x"}')
    s = suggest(session, gw, run, settings_for())
    assert s.suggested_code == "other_with_text"
    assert s.whitelisted is False


def test_case_mismatch_code_is_stored_as_other_with_text(session, org_id, site_id):
    seed_codes(session, org_id, site_id)
    run = _run(session, org_id, site_id)
    gw = FakeGateway('{"suggested_code": "Customer_Cancelled", "confidence": 0.7, "rationale": "大小写不符"}')
    s = suggest(session, gw, run, settings_for())
    assert s.suggested_code == "other_with_text"


def test_broken_json_and_non_string_code_fall_back(session, org_id, site_id):
    seed_codes(session, org_id, site_id)
    run = _run(session, org_id, site_id)
    # 编码非法 → 回落 other_with_text；confidence 只做 0~1 截断，非法值记 0
    cases = (
        ("抱歉我无法判断", "0.000"),
        ('{"suggested_code": 123, "confidence": 0.6}', "0.600"),
        ('{"confidence": 0.5}', "0.500"),
        ('{"suggested_code": ["a"], "confidence": "高"}', "0.000"),
        ('{"suggested_code": "customer_cancelled", "confidence": 7}', "1.000"),
    )
    for raw, conf in cases:
        s = suggest(session, FakeGateway(raw), run, settings_for())
        if "customer_cancelled" not in raw:
            assert s.suggested_code == "other_with_text", raw
            assert s.whitelisted is False
        assert s.confidence == Decimal(conf), raw


def test_valid_code_passes_through(session, org_id, site_id):
    seed_codes(session, org_id, site_id)
    run = _run(session, org_id, site_id)
    gw = FakeGateway('{"suggested_code": " customer_cancelled ", "confidence": 0.93, "rationale": "原文提到客户取消"}')
    s = suggest(session, gw, run, settings_for())
    assert s.suggested_code == "customer_cancelled"
    assert s.whitelisted is True


def test_normalize_code_rejects_bool_and_whitespace():
    active = {"a_code", "other_with_text"}
    assert normalize_code(True, active) == ("other_with_text", False)
    assert normalize_code("   ", active) == ("other_with_text", False)
    assert normalize_code(None, active) == ("other_with_text", False)
    assert normalize_code(" a_code ", active) == ("a_code", True)


def test_parse_ai_json_tolerates_fence_and_noise():
    body = '{"suggested_code": "venue_conflict", "confidence": 0.8, "rationale": "r"}'
    assert parse_ai_json(chr(96) * 3 + 'json' + chr(10) + body + chr(10) + chr(96) * 3)["suggested_code"] == "venue_conflict"
    assert parse_ai_json("结论如下：" + body + " 以上")["suggested_code"] == "venue_conflict"
    assert parse_ai_json("") == {}


def test_prompt_contains_only_active_codes(session, org_id, site_id):
    seed_codes(session, org_id, site_id)
    codes = load_active_codes(session, org_id)
    system_prompt, _ = render_prompt(classifier.load_prompt_template(), codes, "文本", "模板", "步骤")
    for row in read_codes():
        if row["is_active"] == "1":
            assert "- " + row["code"] + ":" in system_prompt
        else:
            assert "- " + row["code"] + ":" not in system_prompt
    assert "{{CODE_LIST}}" not in system_prompt
