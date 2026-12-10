"""夹具关联性守卫：测试会话必须与接口层落在同一 schema、同一份数据上。

若 DB_SCHEMA 与 TEST_DB_SCHEMA 不一致，测试会话写 A 库、接口读 B 库，
接口层用例会以 404/空列表的“业务失败”长相掩盖配置错误。这里直接把这种错配变成红。
"""
from __future__ import annotations

import os

from sqlalchemy import text


def test_test_session_and_app_share_schema(session):
    assert os.environ["DB_SCHEMA"] == os.environ["TEST_DB_SCHEMA"], (
        "DB_SCHEMA 与 TEST_DB_SCHEMA 必须一致：" + os.environ["DB_SCHEMA"] + " vs " + os.environ["TEST_DB_SCHEMA"]
    )


def test_test_session_is_inside_declared_schema(session):
    current = session.execute(text("select current_schema()")).scalar_one()
    assert current == os.environ["TEST_DB_SCHEMA"], current
