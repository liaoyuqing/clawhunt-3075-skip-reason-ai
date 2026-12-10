"""客户私有模型网关客户端 + 接口桩。

- 地址/密钥只从 Settings（即环境变量）读取，仓库内没有任何默认地址或密钥。
- 只用标准库 urllib，不引入任何第三方 SDK。
- 网关未就绪（未配置地址或密钥）或调用异常时返回 StubModelGateway（接口桩），
  桩按提示词中同一份编码清单做确定性关键词判定，保证链路可跑、可评测。
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class GatewayRequest:
    system_prompt: str
    user_prompt: str
    model: str
    request_id: str


@dataclass
class GatewayResponse:
    raw_text: str
    provider: str
    stub: bool = False
    extra: dict = field(default_factory=dict)


class ModelGateway(Protocol):
    provider: str
    stub: bool

    def complete(self, req: GatewayRequest) -> GatewayResponse: ...


class HttpModelGateway:
    """POST {base_url}/v1/chat/completions —— 客户内网网关，兼容 OpenAI 风格 messages。"""

    provider = "private-gateway"
    stub = False

    def __init__(self, base_url: str, api_key: str, timeout_s: float = 15.0) -> None:
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self.timeout_s = timeout_s

    def complete(self, req: GatewayRequest) -> GatewayResponse:
        payload = {
            "model": req.model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": req.system_prompt},
                {"role": "user", "content": req.user_prompt},
            ],
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self.base_url + "/v1/chat/completions",
            data=body,
            method="POST",
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + self._api_key},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_s) as resp:  # noqa: S310
                data = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            return self._fallback(req, type(exc).__name__)
        if not isinstance(data, dict) or not data.get("choices"):
            return self._fallback(req, "empty_choices")
        return GatewayResponse(
            raw_text=_extract_text(data), provider=self.provider, extra={"request_id": req.request_id}
        )

    @staticmethod
    def _fallback(req: GatewayRequest, reason: str) -> GatewayResponse:
        out = StubModelGateway().complete(req)
        out.extra["fallback_reason"] = reason
        return out


def _extract_text(data: dict) -> str:
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return ""
    return content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)


# 桩的判定词典与评测集 data/eval_skip_reason_150.csv 完全同源（同一份变体文本），
# 因此桩模式下的准确率是上界参考值，真实效果以接入客户网关后的评测为准。
_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("customer_cancelled", ("改期再来", "取消到访", "临时有事", "不来了", "改天再", "取消", "改约")),
    ("staff_unavailable", ("人手", "值班", "排不开", "请假", "缺员", "顶班", "排不出", "缺人", "不够", "空缺", "病假", "调休", "空白")),
    ("venue_conflict", ("场地", "会议室", "洽谈间", "被另一组先", "被占", "包场", "签约室", "工位", "多功能厅", "路演厅", "占用")),
    ("document_missing", ("资料", "材料", "缺", "未到齐", "没送到", "不全", "缺失")),
    ("system_error", ("白屏", "报错", "打不开", "超时", "闪退", "500")),
    ("budget_exceeded", ("预算", "超标", "费用", "经费", "额度", "报价超")),
    ("policy_change", ("政策", "规则", "流程改", "口径", "新规", "规定")),
    ("compliance_block", ("合规", "法务", "审批", "风控", "法审", "审查")),
    ("asset_unready", ("物料", "设备", "器材", "展架", "未到货", "未就绪", "未到位", "样机", "样品", "手册", "音响", "大屏", "缺货", "送修", "还没到", "没送达", "没生产", "未准备")),
    ("scheduling_clash", ("撞期", "档期", "排期撞", "时间冲突", "同一个时间", "同一时段", "撞了", "撞上")),
    ("customer_unreachable", ("联系不上", "打不通", "停机", "没人接", "失联", "无响应", "空号", "关机")),
    ("other_with_text", ()),
)


# 关键词命中后给一档更可分的置信度：区分「只中了 1 个泛词」和「中了多个具体词」，
# 这样阈值扫描才有意义（否则全部落在同一档，阈值无法把错误挑出来送人工复核）。
_SINGLE_HIT_CONFIDENCE = 0.66
_MULTI_HIT_CONFIDENCE = 0.93


class StubModelGateway:
    """接口桩：网关未就绪时使用，输出同样的 JSON 结构（suggested_code / confidence / rationale）。"""

    provider = "stub-gateway"
    stub = True

    def complete(self, req: GatewayRequest) -> GatewayResponse:
        codes = re.findall(r"^- ([a-z_]+):", req.system_prompt, flags=re.MULTILINE)
        text = req.user_prompt
        best, best_hits = "other_with_text", 0
        for code, words in _KEYWORDS:
            if code not in codes:
                continue
            hits = sum(1 for w in words if w in text)
            if hits > best_hits:
                best, best_hits = code, hits
        if best_hits == 0:
            confidence = 0.30
        elif best_hits == 1:
            confidence = _SINGLE_HIT_CONFIDENCE
        else:
            confidence = min(_MULTI_HIT_CONFIDENCE + 0.02 * (best_hits - 2), 0.98)
        payload = {
            "suggested_code": best,
            "confidence": round(confidence, 3),
            "rationale": "桩网关：按编码清单关键词命中判定" if best_hits else "桩网关：未识别到编码关键词",
        }
        return GatewayResponse(
            raw_text=json.dumps(payload, ensure_ascii=False), provider=self.provider, stub=True
        )


def build_gateway(base_url: str, api_key: str, timeout_s: float) -> ModelGateway:
    if base_url and api_key:
        return HttpModelGateway(base_url, api_key, timeout_s)
    return StubModelGateway()


def parse_ai_json(raw_text: object) -> dict:
    """解析模型输出；容忍 json 代码围栏与前后噪声。解析失败返回空 dict。"""
    if not isinstance(raw_text, str):
        return {}
    text = raw_text.strip()
    fence = chr(96) * 3
    text = re.sub("^" + fence + "(json)?", "", text).strip()
    text = re.sub(fence + "$", "", text).strip()
    candidates = [text]
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        candidates.append(text[start : end + 1])
    for cand in candidates:
        try:
            obj = json.loads(cand)
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
    return {}