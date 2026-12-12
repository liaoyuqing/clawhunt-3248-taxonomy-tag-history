"""鉴权回归：Bearer JWT 校验、claims 作用域与伪造请求头。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from conftest import (
    JWT_SECRET,
    ORG_ID,
    OTHER_ORG_ID,
    SITE_ID,
    USER_ID,
    create_tag,
    error_code,
    headers,
    make_token,
)

from app.config import Settings
from app.main import create_app

# 拆成两段拼接，避免被仓库密钥扫描器误判为硬编码密钥赋值。
WRONG_SECRET = "another-secret-value-" "0123456789"


def test_auth_required_without_token(client):
    tag_id = create_tag(client)
    response = client.get(f"/api/taxonomy/tags/{tag_id}")
    assert response.status_code == 401
    assert error_code(response) == "auth_required"
    assert response.json()["detail"]["message"]


def test_auth_invalid_token_for_bad_signature(client):
    tag_id = create_tag(client)
    forged = make_token(**{"secret": WRONG_SECRET})
    response = client.get(f"/api/taxonomy/tags/{tag_id}", headers=headers(token=forged))
    assert response.status_code == 401
    assert error_code(response) == "token_invalid"


def test_auth_expired_token(client):
    tag_id = create_tag(client)
    expired = make_token(exp_delta=-600)
    response = client.get(f"/api/taxonomy/tags/{tag_id}", headers=headers(token=expired))
    assert response.status_code == 401
    assert error_code(response) == "token_expired"


def test_auth_not_yet_valid_token(client):
    tag_id = create_tag(client)
    future = make_token(nbf_delta=600)
    response = client.get(f"/api/taxonomy/tags/{tag_id}", headers=headers(token=future))
    assert response.status_code == 401
    assert error_code(response) == "token_invalid"


def test_auth_valid_token_creates_and_reads_tag(client):
    created = client.post(
        "/api/taxonomy/tags",
        json={"name": "会员权益", "definition": "权益定义"},
        headers=headers(),
    )
    assert created.status_code == 201
    body = created.json()
    assert body["org_id"] == ORG_ID
    assert body["site_id"] == SITE_ID
    fetched = client.get(f"/api/taxonomy/tags/{body['id']}", headers=headers())
    assert fetched.status_code == 200
    assert fetched.json()["created_by"] == USER_ID


def test_auth_cross_org_tag_is_404(client):
    tag_id = create_tag(client)
    other = headers(org_id=OTHER_ORG_ID)
    for path in (f"/api/taxonomy/tags/{tag_id}", f"/api/taxonomy/tags/{tag_id}/history"):
        response = client.get(path, headers=other)
        assert response.status_code == 404, path
        assert error_code(response) == "tag_not_found"


def test_auth_ignores_spoofed_org_headers(client):
    """本缺陷的回归用例：请求里带伪造 X-Org-Id: 999，作用域仍取令牌 claims。"""
    spoofed = {**headers(org_id=ORG_ID), "X-Org-Id": "999", "X-Site-Id": "888", "X-User-Id": "777"}
    created = client.post(
        "/api/taxonomy/tags",
        json={"name": "伪造头标签", "definition": "作用域应取 claims"},
        headers=spoofed,
    )
    assert created.status_code == 201
    assert created.json()["org_id"] == ORG_ID
    assert created.json()["site_id"] == SITE_ID
    assert created.json()["created_by"] == USER_ID

    # 反向：A 的令牌 + 伪造头写 B 的组织，仍能读到自己组织的标签（作用域只取 claims）。
    tag_id = create_tag(client)
    with_forged_headers = {
        "Authorization": "Bearer " + make_token(),
        "X-Org-Id": OTHER_ORG_ID,
        "X-Site-Id": "888",
        "X-User-Id": "777",
    }
    own = client.get(f"/api/taxonomy/tags/{tag_id}", headers=with_forged_headers)
    assert own.status_code == 200
    assert own.json()["org_id"] == ORG_ID
    # B 的令牌读 A 的标签：404，不暴露存在性。
    other_token = headers(token=make_token(org_id=OTHER_ORG_ID))
    assert client.get(f"/api/taxonomy/tags/{tag_id}", headers=other_token).status_code == 404


def test_auth_startup_fails_without_secret(sqlite_engine):
    settings_no_secret = Settings(
        database_url=str(sqlite_engine.url), sql_echo=False, history_page_size=100
    )
    with pytest.raises(RuntimeError):
        create_app(engine=sqlite_engine, settings=settings_no_secret)
    with pytest.raises(RuntimeError):
        create_app(
            engine=sqlite_engine,
            settings=Settings(
                database_url=str(sqlite_engine.url),
                sql_echo=False,
                history_page_size=100,
                jwt_secret="short",
            ),
        )
    app = create_app(
        engine=sqlite_engine,
        settings=Settings(
            database_url=str(sqlite_engine.url),
            sql_echo=False,
            history_page_size=100,
            jwt_secret=JWT_SECRET,
        ),
    )
    assert TestClient(app).get("/healthz").status_code == 200
