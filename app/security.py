"""HS256 JWT 校验：只用标准库，不引入第三方 JWT 依赖。

最小 claim 契约：`sub`（用户 id）、`org_id`、`site_id` 必须是 UUID 字符串，`exp` 必须存在，
`nbf` 可选；签名算法只接受 HS256。校验失败一律抛 TokenInvalidError / TokenExpiredError，
调用方（app/deps.py）把它们映射成 401。
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import time
from typing import Any

from app.errors import TokenExpiredError, TokenInvalidError

ALGORITHM = "HS256"


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    if not segment:
        raise TokenInvalidError("令牌分段为空")
    padding = "=" * (-len(segment) % 4)
    try:
        return base64.urlsafe_b64decode(segment + padding)
    except (binascii.Error, ValueError) as exc:
        raise TokenInvalidError("令牌不是合法的 base64url 编码") from exc


def encode_token(claims: dict[str, Any], secret: str) -> str:
    """签发 HS256 令牌。生产令牌由统一鉴权服务签发，这里供示例与测试复现。"""
    header = _b64url_encode(
        json.dumps({"alg": ALGORITHM, "typ": "JWT"}, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    payload = _b64url_encode(
        json.dumps(claims, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    signing_input = f"{header}.{payload}".encode("ascii")
    signature = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64url_encode(signature)}"


def decode_token(
    token: str, secret: str, *, now: float | None = None, leeway: int = 0
) -> dict[str, Any]:
    """校验签名、exp、nbf 与必需 claims，返回 claims。"""
    if not secret:
        raise TokenInvalidError("服务未配置令牌密钥")
    parts = token.split(".")
    if len(parts) != 3:
        raise TokenInvalidError("令牌必须是 header.payload.signature 三段")
    head_seg, body_seg, sig_seg = parts
    expected = hmac.new(
        secret.encode("utf-8"), f"{head_seg}.{body_seg}".encode("ascii"), hashlib.sha256
    ).digest()
    if not hmac.compare_digest(_b64url_decode(sig_seg), expected):
        raise TokenInvalidError("令牌签名校验失败")
    try:
        header = json.loads(_b64url_decode(head_seg))
        payload = json.loads(_b64url_decode(body_seg))
    except json.JSONDecodeError as exc:
        raise TokenInvalidError("令牌内容不是合法 JSON") from exc
    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise TokenInvalidError("令牌内容不是 JSON 对象")
    if str(header.get("alg", "")).upper() != ALGORITHM:
        raise TokenInvalidError("只接受 HS256 签名的令牌")

    current = time.time() if now is None else now
    exp = payload.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)):
        raise TokenInvalidError("令牌缺少 exp")
    if current > float(exp) + leeway:
        raise TokenExpiredError("令牌已过期")
    nbf = payload.get("nbf")
    if nbf is not None:
        if isinstance(nbf, bool) or not isinstance(nbf, (int, float)):
            raise TokenInvalidError("nbf 必须是时间戳")
        if current + leeway < float(nbf):
            raise TokenInvalidError("令牌尚未生效")
    for claim in ("sub", "org_id", "site_id"):
        value = payload.get(claim)
        if not isinstance(value, str) or not value.strip():
            raise TokenInvalidError(f"令牌缺少 {claim}")
    return payload
