"""鉴权回归：RS256 验签、对称作废、算法混淆与 claims 作用域。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from conftest import (
    DEV_HS256_SECRET,
    JWT_KID,
    ORG_ID,
    OTHER_ORG_ID,
    PUBLIC_KEY_PEM,
    SITE_ID,
    USER_ID,
    create_tag,
    error_code,
    headers,
    make_alg_none_token,
    make_hs256_token,
    make_token,
    settings_for,
)

from app.main import create_app


def test_auth_required_without_token(client):
    tag_id = create_tag(client)
    response = client.get(f"/api/taxonomy/tags/{tag_id}")
    assert response.status_code == 401
    assert error_code(response) == "auth_required"
    assert response.json()["detail"]["message"]


def test_auth_invalid_token_for_bad_signature(client):
    tag_id = create_tag(client)
    forged = make_token()[:-6] + "AAAAAA"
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


def test_auth_valid_rs256_token_creates_and_reads_tag(client):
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
    """回归用例：请求里带伪造 X-Org-Id: 999，作用域仍取令牌 claims。"""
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
    other_token = headers(token=make_token(org_id=OTHER_ORG_ID))
    assert client.get(f"/api/taxonomy/tags/{tag_id}", headers=other_token).status_code == 404


def test_auth_kid_mismatch_rejected(client):
    tag_id = create_tag(client)
    response = client.get(
        f"/api/taxonomy/tags/{tag_id}", headers=headers(token=make_token(kid="another-key"))
    )
    assert response.status_code == 401
    assert error_code(response) == "token_invalid"
    assert "kid" in response.json()["detail"]["message"]


def test_auth_startup_fails_without_public_key(sqlite_engine):
    """生产形态：没有公钥就拒绝启动，不允许悄悄退化成对称模式。"""
    with pytest.raises(RuntimeError, match="TAXONOMY_JWT_PUBLIC_KEY"):
        create_app(engine=sqlite_engine, settings=settings_for(sqlite_engine, public_key="", kid=""))
    with pytest.raises(RuntimeError):
        create_app(
            engine=sqlite_engine,
            settings=settings_for(
                sqlite_engine, public_key="", kid="", allow_hs256=True, **{"jwt_secret": "short"}
            ),
        )
    app = create_app(engine=sqlite_engine, settings=settings_for(sqlite_engine))
    assert TestClient(app).get("/healthz").status_code == 200


def test_auth_hs256_rejected_without_dev_switch(client):
    """HS256 未显式开启时一律 401，验签方不持可伪造任意令牌的对称密钥。"""
    tag_id = create_tag(client)
    token = make_hs256_token(**{"secret": DEV_HS256_SECRET})
    response = client.get(f"/api/taxonomy/tags/{tag_id}", headers=headers(token=token))
    assert response.status_code == 401
    assert error_code(response) == "token_invalid"
    assert "HS256" in response.json()["detail"]["message"]


def test_auth_alg_confusion_public_key_as_hmac_secret_rejected(client):
    """算法混淆：把公钥 PEM 当 HMAC 密钥签 HS256，必须 401。"""
    tag_id = create_tag(client)
    token = make_hs256_token(**{"secret": PUBLIC_KEY_PEM})
    response = client.get(f"/api/taxonomy/tags/{tag_id}", headers=headers(token=token))
    assert response.status_code == 401
    assert error_code(response) == "token_invalid"


def test_auth_alg_none_rejected(client):
    tag_id = create_tag(client)
    response = client.get(
        f"/api/taxonomy/tags/{tag_id}", headers=headers(token=make_alg_none_token())
    )
    assert response.status_code == 401
    assert error_code(response) == "token_invalid"


def test_auth_hs256_dev_mode_with_warning(sqlite_engine, monkeypatch):
    """本地开发开关打开且未配公钥时接受 HS256，并在启动时打印 warn。"""
    settings = settings_for(
        sqlite_engine, public_key="", kid="", allow_hs256=True, **{"jwt_secret": DEV_HS256_SECRET}
    )
    messages: list[str] = []

    class _RecordingLogger:
        def warning(self, message: str, *args, **kwargs) -> None:
            messages.append(str(message))

    # 直接替换模块级 logger：不依赖 logging 全局级别，避免用例间互相污染
    monkeypatch.setattr("app.main.logger", _RecordingLogger())
    app = create_app(engine=sqlite_engine, settings=settings)
    assert any("[warn] HS256 dev mode" in message for message in messages), messages
    token = make_hs256_token(**{"secret": DEV_HS256_SECRET}, org_id=ORG_ID)
    with TestClient(app) as dev_client:
        created = dev_client.post(
            "/api/taxonomy/tags",
            json={"name": "开发模式标签", "definition": "HS256 dev mode"},
            headers=headers(token=token),
        )
        assert created.status_code == 201, created.text
        tag_id = created.json()["id"]
        ok = dev_client.get(f"/api/taxonomy/tags/{tag_id}", headers=headers(token=token))
        assert ok.status_code == 200
        # 开发模式下 RS256 令牌也应被拒（没有公钥可用）
        assert dev_client.get(
            f"/api/taxonomy/tags/{tag_id}", headers=headers(token=make_token())
        ).status_code == 401
