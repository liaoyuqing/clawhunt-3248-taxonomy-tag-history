"""version 查询参数：Pydantic 边界先于任何 DB 查询，非法值不得落库。

路由签名是 `version: int | None = Query(default=None, ge=1, le=2**31 - 1)`，
FastAPI 在进入 endpoint 之前就返回 422，因此这些请求不应产生任何 SQL。
"""
from __future__ import annotations

import pytest
from sqlalchemy import event

from conftest import create_tag, error_code, headers, patch_tag

INVALID_VALUES = ["abc", "0", "-1", "99999999999999999999", "2.5", "1e3", "%20"]


def _sql_counter(engine):
    counter = {"count": 0}

    def before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        counter["count"] += 1

    event.listen(engine, "before_cursor_execute", before_cursor_execute)
    return counter, before_cursor_execute


@pytest.mark.parametrize("raw", INVALID_VALUES)
def test_version_param_invalid_values_are_422_without_db_query(client, sqlite_engine, raw):
    tag_id = create_tag(client)
    counter, listener = _sql_counter(sqlite_engine)
    try:
        response = client.get(f"/api/taxonomy/tags/{tag_id}?version={raw}", headers=headers())
    finally:
        event.remove(sqlite_engine, "before_cursor_execute", listener)
    assert response.status_code == 422, (raw, response.text)
    assert error_code(response) == "validation_error"
    assert counter["count"] == 0, f"非法 version 不应触达数据库，实际执行 {counter['count']} 条 SQL"


def test_version_param_valid_two_returns_200(client, sqlite_engine):
    tag_id = create_tag(client, name="参数校验V1", definition="定义V1")
    for expected, name in enumerate(["参数校验V2", "参数校验V3"], start=1):
        assert patch_tag(client, tag_id, expected_version=expected, name=name).status_code == 200
    counter, listener = _sql_counter(sqlite_engine)
    try:
        response = client.get(f"/api/taxonomy/tags/{tag_id}?version=2", headers=headers())
    finally:
        event.remove(sqlite_engine, "before_cursor_execute", listener)
    assert response.status_code == 200, response.text
    assert response.json()["version"] == 2
    assert response.json()["name"] == "参数校验V2"
    assert counter["count"] > 0


def test_version_param_upper_bound_ok_for_current(client):
    tag_id = create_tag(client)
    response = client.get(f"/api/taxonomy/tags/{tag_id}?version=1", headers=headers())
    assert response.status_code == 200
    assert response.json()["is_current"] is True


def test_version_param_beyond_current_version_is_422_after_int_cast(client):
    tag_id = create_tag(client)
    response = client.get(f"/api/taxonomy/tags/{tag_id}?version=99", headers=headers())
    assert response.status_code == 422
    assert error_code(response) == "invalid_version"


def test_version_param_absent_returns_current(client):
    tag_id = create_tag(client, name="当前版本")
    response = client.get(f"/api/taxonomy/tags/{tag_id}", headers=headers())
    assert response.status_code == 200
    assert response.json()["name"] == "当前版本"
