"""身份解析：只接受 RS256 签名的 Bearer JWT，作用域只从令牌 claims 取。

X-Org-Id / X-Site-Id / X-User-Id 这类请求头一律忽略：上游网关若未剥离客户端自带的同名头，
从请求头回退身份就会把不同组织的标签串给别人，这是本单明确排除的越权路径。

验签只用公钥（TAXONOMY_JWT_PUBLIC_KEY）；HS256 对称模式只在 TAXONOMY_ALLOW_HS256=1
的本地开发场景下生效，且一旦配置了公钥就一律拒绝 HS256 令牌（防算法混淆）。
"""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import Header, Request

from app.errors import AuthRequiredError, TokenInvalidError
from app.schemas import canonical_uuid
from app.security import decode_token


@dataclass(frozen=True)
class Principal:
    org_id: str
    site_id: str
    user_id: str


def get_principal(
    request: Request,
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> Principal:
    """校验 Bearer 令牌并返回调用方作用域；缺失 401 auth_required，非法 401 token_invalid。"""
    if authorization is None or not authorization.strip():
        raise AuthRequiredError("缺少 Bearer 令牌，Authorization 头为空")
    scheme, _, token = authorization.strip().partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise TokenInvalidError("Authorization 头必须是 Bearer <token> 格式")
    settings = request.app.state.settings
    claims = decode_token(
        token.strip(),
        public_key=settings.jwt_public_key or None,
        secret=settings.jwt_secret or None,
        allow_hs256=settings.allow_hs256,
        kid=settings.jwt_kid or None,
    )
    try:
        org_id = canonical_uuid(claims["org_id"])
        site_id = canonical_uuid(claims["site_id"])
        user_id = canonical_uuid(claims["sub"])
    except ValueError as exc:
        raise TokenInvalidError("令牌 claims 里的 org_id/site_id/sub 必须是 UUID") from exc
    if not org_id or not site_id or not user_id:
        raise TokenInvalidError("令牌 claims 里的 org_id/site_id/sub 必须是 UUID")
    return Principal(org_id=org_id, site_id=site_id, user_id=user_id)
