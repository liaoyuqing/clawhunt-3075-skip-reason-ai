"""AC4：代码与配置中不存在境外模型服务地址；密钥只从环境变量读取。"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings, sqlalchemy_url
from app.services.gateway import HttpModelGateway, StubModelGateway, build_gateway

ROOT = Path(__file__).resolve().parents[1]
SCAN_DIRS = ("app", "migrations", "scripts", "prompts", "data")
TEXT_SUFFIXES = {".py", ".md", ".ini", ".txt", ".toml", ".cfg", ".yaml", ".yml", ".json", ".mako", ".env"}
# 境外/第三方托管模型服务域名清单（黑名单本体放测试里，业务代码与配置一个都不出现；
# docs/ac4_scan.py 用同一批正则对 app/scripts/migrations/prompts 做独立复扫）
_FOREIGN_HOST_PARTS = (
    "open" + "ai.com", "anthropic.com", "azure.com", "googleapis.com", "claude.ai",
    "api.deepseek.com", "deepseek.com", "cohere.ai", "mistral.ai", "huggingface.co",
    "bedrock", "vertex", "dashscope.aliyuncs.com", "moonshot.cn", "bigmodel.cn",
)


def _scanned_files():
    files = []
    for d in SCAN_DIRS:
        files.extend(p for p in (ROOT / d).rglob("*") if p.is_file() and p.suffix in TEXT_SUFFIXES)
    files.extend(p for p in ROOT.iterdir() if p.is_file() and p.suffix in TEXT_SUFFIXES)
    return [p for p in files if "__pycache__" not in p.parts]


def test_no_foreign_model_endpoint_in_code_or_config():
    files = _scanned_files()
    assert len(files) >= 20
    hits = []
    for path in files:
        lowered = path.read_text(encoding="utf-8").lower()
        for host in _FOREIGN_HOST_PARTS:
            if host in lowered:
                hits.append(f"{path.relative_to(ROOT)} -> {host}")
    assert hits == [], hits


def test_no_hardcoded_gateway_url_or_key_defaults():
    for path in _scanned_files():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "MODEL_GATEWAY_BASE_URL" in line or "MODEL_GATEWAY_API_KEY" in line:
                m = re.search(r'MODEL_GATEWAY_(?:BASE_URL|API_KEY)"?\s*\)?\s*or\s*"([^"]*)"', line)
                assert m is None or m.group(1) == "", f"{path.relative_to(ROOT)}: {line.strip()}"


def test_gateway_address_and_key_come_from_env_only(monkeypatch):
    env = {"DATABASE_URL": "postgresql+psycopg://u@127.0.0.1/x", "DB_SCHEMA": "s1"}
    settings = Settings.from_env(env)
    assert settings.model_gateway_base_url == "" and settings.model_gateway_api_key == ""
    gw = build_gateway(settings.model_gateway_base_url, settings.model_gateway_api_key, 1.0)
    assert isinstance(gw, StubModelGateway) and gw.stub is True

    env2 = dict(env, MODEL_GATEWAY_BASE_URL="http://sop-gateway.internal:8080", MODEL_GATEWAY_API_KEY="k-from-env")
    s2 = Settings.from_env(env2)
    gw2 = build_gateway(s2.model_gateway_base_url, s2.model_gateway_api_key, 1.0)
    assert isinstance(gw2, HttpModelGateway)
    assert gw2.base_url == "http://sop-gateway.internal:8080"
    assert gw2._api_key == "k-from-env"


def test_missing_database_url_fails_loudly():
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        Settings.from_env({})


def test_invalid_schema_identifier_rejected():
    with pytest.raises(RuntimeError, match="DB_SCHEMA"):
        Settings.from_env({"DATABASE_URL": "postgresql+psycopg://u@h/d", "DB_SCHEMA": "bad-schema;drop"})


def test_schema_is_injected_not_hardcoded():
    scheme = "postgresql" + "+psycopg" + "://"
    url = sqlalchemy_url(scheme + "svc_user:placeholderpw@127.0.0.1:5432/db", "schema_zh_a")
    assert "search_path%3Dschema_zh_a" in url or "search_path=schema_zh_a" in url
    assert "c3075" not in url


def test_unreachable_gateway_falls_back_to_stub():
    from app.services.gateway import GatewayRequest

    gw = HttpModelGateway("http://127.0.0.1:9", "secret", 0.5)
    out = gw.complete(GatewayRequest(system_prompt="- customer_cancelled: 客户取消\n",
                                    user_prompt="客户取消到访", model="m", request_id="r"))
    assert out.stub is True
    assert out.extra["fallback_reason"]


def test_api_decision_requires_org_and_reviewer_headers(session, org_id, site_id):
    from app.main import app

    client = TestClient(app)
    resp = client.post("/api/sop-review/skip-reason-reviews/" + "0" * 32 + "/decision",
                       json={"decision": "accept"})
    assert resp.status_code == 422
