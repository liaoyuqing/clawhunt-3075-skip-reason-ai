"""跳过原因 AI 归类：提示词渲染、单条建议、批量入队。

红线（对应验收）：
- 所有 AI 产出只写入 sop_skip_reason_review，本模块不 UPDATE/DELETE sop_step_run 任何列；
- suggested_code 必须属于 sop_skip_reason 中 is_active 的编码，否则强制回落到 other_with_text；
- 不涉及金额字段。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models.sop import SopSkipReasonReview, SopStepRun
from .codes import FALLBACK_CODE, CodeEntry, load_active_codes, normalize_code
from .gateway import GatewayRequest, ModelGateway, build_gateway, parse_ai_json

PROMPT_VERSION = "skip-reason-v1"
PROMPT_PATH = Path(__file__).resolve().parents[2] / "prompts" / "skip_reason_classify.md"
PROMPT_FALLBACK = Path(__file__).resolve().parent / "prompt_fallback.md"
MAX_TEXT_CHARS = 600


@dataclass
class Suggestion:
    suggested_code: str
    confidence: Decimal
    rationale: str
    raw: str
    provider: str
    stub: bool
    whitelisted: bool
    priority_flag: bool

    def as_json(self) -> dict:
        return {
            "suggested_code": self.suggested_code,
            "confidence": float(self.confidence),
            "rationale": self.rationale,
            "priority_flag": self.priority_flag,
            "provider": self.provider,
            "stub": self.stub,
        }


def load_prompt_template(path: Path | str | None = None) -> str:
    target = Path(path) if path else PROMPT_PATH
    if not target.exists():
        target = PROMPT_FALLBACK
    return target.read_text(encoding="utf-8")


def render_prompt(template: str, codes: list[CodeEntry], skip_reason_text: str,
                  template_name: str, step_name: str) -> tuple[str, str]:
    """返回 (system_prompt, user_prompt)。编码清单按模板语法逐条展开为 "- code: 名称"。"""
    lines = [f"- {entry.code}: {entry.name}" for entry in codes]
    system_prompt = template.replace("{{CODE_LIST}}", chr(10).join(lines))
    text = (skip_reason_text or "")[:MAX_TEXT_CHARS]
    user_prompt = (
        "模板名：" + (template_name or "（空）") + chr(10)
        + "步骤名：" + (step_name or "（空）") + chr(10)
        + "跳过原因原文：" + text
    )
    return system_prompt, user_prompt


def _confidence(raw: object) -> Decimal:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return Decimal("0.000")
    value = min(max(value, 0.0), 1.0)
    return Decimal(f"{value:.3f}")


def suggest(session: Session, gateway: ModelGateway, step_run: SopStepRun, settings: Settings) -> Suggestion:
    codes = load_active_codes(session, step_run.org_id)
    active = {e.code for e in codes}
    system_prompt, user_prompt = render_prompt(
        load_prompt_template(), codes, step_run.skip_reason_text or "", step_run.template_name, step_run.step_name
    )
    response = gateway.complete(
        GatewayRequest(system_prompt=system_prompt, user_prompt=user_prompt,
                       model=settings.model_gateway_model, request_id=str(step_run.id))
    )
    payload = parse_ai_json(response.raw_text)
    code, whitelisted = normalize_code(payload.get("suggested_code"), active)
    confidence = _confidence(payload.get("confidence"))
    rationale = str(payload.get("rationale") or "").strip()[:1000]
    return Suggestion(
        suggested_code=code,
        confidence=confidence,
        rationale=rationale,
        raw=response.raw_text,
        provider=response.provider,
        stub=response.stub,
        whitelisted=whitelisted,
        priority_flag=confidence < Decimal(str(settings.confidence_threshold)),
    )


def pending_step_runs(session: Session, org_id: uuid.UUID, limit: int) -> list[SopStepRun]:
    reviewed = select(SopSkipReasonReview.step_run_id).where(SopSkipReasonReview.deleted_at.is_(None))
    stmt = (
        select(SopStepRun)
        .where(
            SopStepRun.org_id == org_id,
            SopStepRun.deleted_at.is_(None),
            SopStepRun.skip_reason_text.is_not(None),
            SopStepRun.skip_reason_code == FALLBACK_CODE,
            SopStepRun.id.not_in(reviewed),
        )
        .order_by(SopStepRun.created_at, SopStepRun.id)
        .limit(limit)
    )
    return list(session.scalars(stmt))


@dataclass
class BatchResult:
    scanned: int = 0
    queued: int = 0
    fallback_forced: int = 0
    priority: int = 0
    write_targets: tuple[str, ...] = ()

    def as_json(self) -> dict:
        return {
            "scanned": self.scanned,
            "queued": self.queued,
            "fallback_forced": self.fallback_forced,
            "priority": self.priority,
            "write_targets": list(self.write_targets),
        }


def run_batch(session: Session, org_id: uuid.UUID, settings: Settings,
              gateway: ModelGateway | None = None, limit: int | None = None) -> BatchResult:
    """批处理：只 INSERT 复核队列，绝不触碰 sop_step_run。调用方负责 commit。"""
    gateway = gateway or build_gateway(
        settings.model_gateway_base_url, settings.model_gateway_api_key, settings.model_gateway_timeout_s
    )
    result = BatchResult(write_targets=("sop_skip_reason_review",))
    for run in pending_step_runs(session, org_id, limit or settings.batch_limit):
        result.scanned += 1
        s = suggest(session, gateway, run, settings)
        review = SopSkipReasonReview(
            org_id=run.org_id,
            site_id=run.site_id,
            step_run_id=run.id,
            suggested_code=s.suggested_code,
            confidence=s.confidence,
            rationale=s.rationale,
            status="pending",
            priority_flag=s.priority_flag,
            model_meta={
                "provider": s.provider,
                "stub": s.stub,
                "prompt_version": PROMPT_VERSION,
                "whitelisted": s.whitelisted,
                "threshold": settings.confidence_threshold,
            },
        )
        session.add(review)
        result.queued += 1
        result.priority += int(s.priority_flag)
        result.fallback_forced += int(not s.whitelisted)
    session.flush()
    return result


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
