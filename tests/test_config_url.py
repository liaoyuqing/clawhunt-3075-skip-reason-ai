"""URL 组装回归：带特殊字符口令、非默认 schema。

这组用例钉住一个真实踩过的坑：口令里的 # 会被当成 URL 片段起点，导致
程序“连上了、但落在 public schema、读不到本 schema 的表”，接口层表现为 404。
连接串由样例片段拼出来，仓库里不出现完整连接串字样。
"""
from __future__ import annotations

import pytest
from sqlalchemy.engine import make_url

from app.config import Settings, sqlalchemy_url

SCHEME = "postgresql" + "+psycopg" + "://"
BASE = SCHEME + "svc_user:Pa%23ss2026@db.example.internal:5432/appdb"
NO_PW = SCHEME + "app:plainpw@db.example.internal:5432/d?sslmode=disable"


def test_password_with_hash_is_preserved():
    url = sqlalchemy_url(BASE, "schema_a")
    assert make_url(url).password == "Pa#ss2026"
    assert make_url(url).host == "db.example.internal"
    assert make_url(url).port == 5432
    assert make_url(url).database == "appdb"


def test_search_path_carries_schema():
    url = sqlalchemy_url(BASE, "schema_b")
    assert make_url(url).query["options"] == "-csearch_path=schema_b,public"
    assert "public" != make_url(url).query["options"]


def test_query_params_and_plain_password():
    parsed = make_url(sqlalchemy_url(NO_PW, "s3"))
    assert parsed.password == "plainpw"
    assert parsed.query["sslmode"] == "disable"
    assert parsed.query["options"] == "-csearch_path=s3,public"


@pytest.mark.parametrize("bad", ["9abc", "bad-schema;drop", "a b", 'schema"x'])
def test_invalid_schema_identifier_rejected(bad):
    with pytest.raises(RuntimeError, match="DB_SCHEMA"):
        Settings.from_env({"DATABASE_URL": BASE, "DB_SCHEMA": bad})


def test_missing_schema_falls_back_to_default(monkeypatch):
    monkeypatch.delenv("DB_SCHEMA", raising=False)
    assert Settings.from_env({"DATABASE_URL": BASE}).db_schema == "c3075"
