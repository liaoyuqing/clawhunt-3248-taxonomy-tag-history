"""pytest 公共夹具：默认 SQLite，设置 TEST_DATABASE_URL 后追加 PG16 用例。

令牌用临时生成的 RSA 2048 密钥对签发（RS256），私钥只存在于测试进程内存里，仓库不含私钥。
PG16 用例在独立 schema ch3248_test 中建表，跑完即删，不影响同库中其它人的对象。
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest
import sqlalchemy as sa
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import Settings
from app.db import create_engine_from_url
from app.main import create_app
from app.models import Base
from app.security import encode_token

ORG_ID = "11111111-1111-4111-8111-111111111111"
SITE_ID = "22222222-2222-4222-8222-222222222222"
USER_ID = "33333333-3333-4333-8333-333333333333"
OTHER_ORG_ID = "44444444-4444-4444-8444-444444444444"
OTHER_SITE_ID = "55555555-5555-4555-8555-555555555555"
OTHER_USER_ID = "66666666-6666-4666-8666-666666666666"
PG_SCHEMA = "ch3248_test"
JWT_KID = "ch3248-test-key"


def _generate_keypair() -> tuple[str, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")
    public_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    return private_pem, public_pem


# 进程内一次性生成：测试用的私钥不落盘、不入库
PRIVATE_KEY_PEM, PUBLIC_KEY_PEM = _generate_keypair()
# 只用于 HS256 开发模式的对称夹具，长度需通过 create_app 的最小长度校验
DEV_HS256_SECRET = "dev-only-hs256-secret-value-0123456789"


def _claims(org_id, site_id, user_id, exp_delta, nbf_delta) -> dict:
    now = int(time.time())
    claims = {"sub": user_id, "org_id": org_id, "site_id": site_id, "exp": now + exp_delta, "iat": now}
    if nbf_delta is not None:
        claims["nbf"] = now + nbf_delta
    return claims


def make_token(
    *,
    org_id: str = ORG_ID,
    site_id: str = SITE_ID,
    user_id: str = USER_ID,
    exp_delta: int = 3600,
    nbf_delta: int | None = None,
    kid: str | None = JWT_KID,
    private_key: str = PRIVATE_KEY_PEM,
) -> str:
    claims = _claims(org_id, site_id, user_id, exp_delta, nbf_delta)
    return encode_token(claims, private_key=private_key, alg="RS256", kid=kid)


def make_hs256_token(
    *,
    secret: str,
    org_id: str = ORG_ID,
    site_id: str = SITE_ID,
    user_id: str = USER_ID,
    exp_delta: int = 3600,
) -> str:
    return encode_token(
        _claims(org_id, site_id, user_id, exp_delta, None), secret=secret, alg="HS256"
    )


def make_alg_none_token(*, org_id: str = ORG_ID, site_id: str = SITE_ID, user_id: str = USER_ID) -> str:
    import base64
    import json

    def enc(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    header = enc(json.dumps({"alg": "none", "typ": "JWT"}).encode())
    payload = enc(json.dumps(_claims(org_id, site_id, user_id, 3600, None)).encode())
    return f"{header}.{payload}."


def headers(
    org_id: str = ORG_ID,
    site_id: str = SITE_ID,
    user_id: str = USER_ID,
    *,
    token: str | None = None,
) -> dict[str, str]:
    value = token if token is not None else make_token(org_id=org_id, site_id=site_id, user_id=user_id)
    return {"Authorization": "Bearer " + value}


def create_tag(client: TestClient, **overrides) -> str:
    payload = {
        "name": "会员等级",
        "definition": "会员成长体系的等级定义",
        "aliases": ["等级", "vip"],
    }
    payload.update(overrides)
    response = client.post("/api/taxonomy/tags", json=payload, headers=headers())
    assert response.status_code == 201, response.text
    return response.json()["id"]


def patch_tag(client: TestClient, tag_id: str, expected_version: int, **fields):
    payload = dict(fields)
    payload["expected_version"] = expected_version
    return client.patch(f"/api/taxonomy/tags/{tag_id}", json=payload, headers=headers())


def error_code(response) -> str:
    body = response.json()
    assert "detail" in body, body
    return body["detail"]["code"]


def sqlite_url_for(tmp_path: Path) -> str:
    return "sqlite:///" + (tmp_path / "taxonomy.db").as_posix()


def settings_for(engine, *, public_key: str = PUBLIC_KEY_PEM, kid: str = JWT_KID, **overrides) -> Settings:
    base = dict(
        database_url=str(engine.url),
        sql_echo=False,
        history_page_size=100,
        jwt_public_key=public_key,
        jwt_kid=kid,
    )
    base.update(overrides)
    return Settings(**base)


@pytest.fixture()
def sqlite_engine(tmp_path):
    engine = create_engine_from_url(sqlite_url_for(tmp_path))
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture()
def client(sqlite_engine):
    with TestClient(create_app(engine=sqlite_engine, settings=settings_for(sqlite_engine))) as test_client:
        yield test_client


def _pg_base_url() -> str:
    return os.environ.get("TEST_DATABASE_URL", "").strip()


@pytest.fixture(scope="session")
def pg_base_url() -> str:
    url = _pg_base_url()
    if not url:
        pytest.skip("未设置 TEST_DATABASE_URL，跳过 PG16 用例")
    return url


@pytest.fixture(scope="session")
def pg_url(pg_base_url: str) -> str:
    separator = "&" if "?" in pg_base_url else "?"
    url = pg_base_url + separator + "options=-csearch_path%3D" + PG_SCHEMA
    admin = create_engine_from_url(pg_base_url)
    with admin.begin() as connection:
        connection.execute(text(f"DROP SCHEMA IF EXISTS {PG_SCHEMA} CASCADE"))
        connection.execute(text(f"CREATE SCHEMA {PG_SCHEMA}"))
    admin.dispose()
    yield url
    admin = create_engine_from_url(pg_base_url)
    with admin.begin() as connection:
        connection.execute(text(f"DROP SCHEMA IF EXISTS {PG_SCHEMA} CASCADE"))
    admin.dispose()


@pytest.fixture(scope="session")
def pg_engine(pg_url: str):
    from alembic import command
    from alembic.config import Config

    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = pg_url
    try:
        command.upgrade(config, "head")
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous
    engine = create_engine_from_url(pg_url)
    yield engine
    engine.dispose()


@pytest.fixture()
def pg_client(pg_engine):
    with TestClient(create_app(engine=pg_engine, settings=settings_for(pg_engine))) as test_client:
        yield test_client


def pg_available() -> bool:
    return bool(_pg_base_url())
