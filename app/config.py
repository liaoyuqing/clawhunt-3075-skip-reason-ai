"""运行配置：只从环境变量读取（AC4：密钥仅来自环境变量）。"""
from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import quote, unquote, urlsplit, urlunsplit


@dataclass(frozen=True)
class Settings:
    """全部取值来自环境变量；代码中不保存任何地址或密钥默认值。"""

    database_url: str
    db_schema: str
    model_gateway_base_url: str
    model_gateway_api_key: str
    model_gateway_model: str
    model_gateway_timeout_s: float
    confidence_threshold: float
    batch_limit: int

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Settings":
        e = os.environ if env is None else env

        def need(name: str) -> str:
            v = (e.get(name) or "").strip()
            if not v:
                raise RuntimeError(f"缺少必需的环境变量 {name}")
            return v

        schema = (e.get("DB_SCHEMA") or "c3075").strip()
        if not _is_ident(schema):
            raise RuntimeError(f"DB_SCHEMA 非法：{schema!r}")
        return cls(
            database_url=need("DATABASE_URL"),
            db_schema=schema,
            # 模型网关：客户私有部署，地址与密钥都来自环境变量，网关未就绪时由服务层降级为接口桩
            model_gateway_base_url=(e.get("MODEL_GATEWAY_BASE_URL") or "").strip(),
            model_gateway_api_key=(e.get("MODEL_GATEWAY_API_KEY") or "").strip(),
            model_gateway_model=(e.get("MODEL_GATEWAY_MODEL") or "").strip(),
            model_gateway_timeout_s=float(e.get("MODEL_GATEWAY_TIMEOUT_S") or "15"),
            # 默认值取评测脚本给出的建议阈值（evidence/evaluate.log: threshold=0.50），可用环境变量覆盖
            confidence_threshold=float(e.get("SKIP_REASON_CONFIDENCE_THRESHOLD") or "0.50"),
            batch_limit=int(e.get("SKIP_REASON_BATCH_LIMIT") or "200"),
        )


def _is_ident(value: str) -> bool:
    return bool(value) and (value[0].isalpha() or value[0] == "_") and all(c.isalnum() or c == "_" for c in value)


def sqlalchemy_url(database_url: str, schema: str) -> str:
    """把 PG URL 重写为带 search_path 的形式，schema 来自参数而非写死。

    口令里的 #、@、: 等字符必须重新百分号编码，否则会被解析成 URL 片段/主机分隔符，
    表现是“连上了但落在 public schema、读不到本 schema 的表”。
    """
    parts = urlsplit(database_url)
    if parts.password is not None:
        netloc = parts.netloc.replace(":" + parts.password + "@", ":" + quote(unquote(parts.password), safe="") + "@", 1)
    else:
        netloc = parts.netloc
    query = [parts.query] if parts.query else []
    query.append("options=" + quote(f"-csearch_path={schema},public"))
    return urlunsplit((parts.scheme, netloc, parts.path, "&".join(query), parts.fragment))
