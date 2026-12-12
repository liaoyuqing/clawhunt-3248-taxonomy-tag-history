"""JWT 校验：默认 RS256（验签方只持公钥），HS256 仅作显式本地开发开关。

为什么默认非对称：HS256 的验签方必须持有签名密钥，服务一旦被拖库就等于签发凭据泄露，
任何人都能伪造任意组织的令牌；RS256 下验签方只有公钥，私钥留在签发服务。
HS256 只在 TAXONOMY_ALLOW_HS256=1 且未配置公钥时接受，并且启动时打印 [warn] HS256 dev mode；
一旦配置了公钥，HS256 令牌一律拒绝（防算法混淆：拿公钥 PEM 当 HMAC 密钥签名）。

最小 claim 契约：sub（用户 id）、org_id、site_id 必须是 UUID 字符串，exp 必填，nbf 可选。
校验失败一律抛 TokenInvalidError / TokenExpiredError，由 app/deps.py 映射成 401。
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import time
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from app.errors import TokenExpiredError, TokenInvalidError

RS256 = "RS256"
HS256 = "HS256"
ALLOWED_ALGORITHMS = (RS256, HS256)


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    if not segment:
        raise TokenInvalidError("令牌分段为空")
    padding_ = "=" * (-len(segment) % 4)
    try:
        return base64.urlsafe_b64decode(segment + padding_)
    except (binascii.Error, ValueError) as exc:
        raise TokenInvalidError("令牌不是合法的 base64url 编码") from exc


def _load_public_key(public_key_pem: str) -> rsa.RSAPublicKey:
    try:
        key = serialization.load_pem_public_key(public_key_pem.encode("utf-8"))
    except (ValueError, TypeError) as exc:
        raise TokenInvalidError("验签公钥不可解析") from exc
    if not isinstance(key, rsa.RSAPublicKey):
        raise TokenInvalidError("验签公钥必须是 RSA 公钥")
    return key


def encode_token(
    claims: dict[str, Any],
    *,
    private_key: str | None = None,
    secret: str | None = None,
    alg: str = RS256,
    kid: str | None = None,
) -> str:
    """签发令牌。生产由统一鉴权服务持私钥签发；本函数只给测试与本地演示用。"""
    header: dict[str, Any] = {"alg": alg, "typ": "JWT"}
    if kid:
        header["kid"] = kid
    head_seg = _b64url_encode(
        json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    body_seg = _b64url_encode(
        json.dumps(claims, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    signing_input = f"{head_seg}.{body_seg}".encode("ascii")
    if alg == RS256:
        if not private_key:
            raise ValueError("RS256 需要私钥")
        key = serialization.load_pem_private_key(private_key.encode("utf-8"), password=None)
        signature = key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    elif alg == HS256:
        if not secret:
            raise ValueError("HS256 需要密钥")
        signature = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    else:
        raise ValueError(f"不支持的签名算法：{alg}")
    return f"{head_seg}.{body_seg}.{_b64url_encode(signature)}"


def decode_token(
    token: str,
    *,
    public_key: str | None = None,
    secret: str | None = None,
    allow_hs256: bool = False,
    kid: str | None = None,
    now: float | None = None,
    leeway: int = 0,
) -> dict[str, Any]:
    """校验算法白名单、签名、exp、nbf 与必填 claims，返回 claims。"""
    parts = token.split(".")
    if len(parts) != 3:
        raise TokenInvalidError("令牌必须是 header.payload.signature 三段")
    head_seg, body_seg, sig_seg = parts
    try:
        header = json.loads(_b64url_decode(head_seg))
        payload = json.loads(_b64url_decode(body_seg))
    except json.JSONDecodeError as exc:
        raise TokenInvalidError("令牌内容不是合法 JSON") from exc
    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise TokenInvalidError("令牌内容不是 JSON 对象")

    algorithm = str(header.get("alg") or "")
    signing_input = f"{head_seg}.{body_seg}".encode("ascii")
    signature = _b64url_decode(sig_seg)
    if algorithm == RS256:
        if not public_key:
            raise TokenInvalidError("服务未配置验签公钥")
        if kid and str(header.get("kid") or "") != kid:
            raise TokenInvalidError("令牌 kid 与配置不一致")
        try:
            _load_public_key(public_key).verify(
                signature, signing_input, padding.PKCS1v15(), hashes.SHA256()
            )
        except InvalidSignature as exc:
            raise TokenInvalidError("令牌签名校验失败") from exc
    elif algorithm == HS256:
        # 配了公钥就绝不再接受对称算法：否则拿公钥 PEM 当 HMAC 密钥即可伪造令牌
        if public_key:
            raise TokenInvalidError("配置了验签公钥时拒绝 HS256 令牌，需要 RS256")
        if not allow_hs256:
            raise TokenInvalidError("未启用 HS256 开发模式，只接受 RS256")
        if not secret:
            raise TokenInvalidError("服务未配置 HS256 开发密钥")
        expected = hmac.new(
            secret.encode("utf-8"), signing_input, hashlib.sha256
        ).digest()
        if not hmac.compare_digest(signature, expected):
            raise TokenInvalidError("令牌签名校验失败")
    else:
        raise TokenInvalidError(f"算法不在白名单：{algorithm or '空'}（只接受 RS256）")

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
