#!/usr/bin/env python
"""本地开发用：生成一次性 RSA 密钥对并签一枚演示令牌。

生产令牌由统一鉴权服务持私钥签发；这里只是让开发者不必自建 CA 就能跑通 curl 演示。

    python scripts/dev_token.py --out-dir %TEMP%\taxonomy-devkeys

输出四行环境变量（公钥、KID、私钥路径、令牌）。私钥只写到 --out-dir，
不要把该目录放进仓库；服务端只用公钥验签。
"""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.security import encode_token  # noqa: E402

ORG_ID = "11111111-1111-4111-8111-111111111111"
SITE_ID = "22222222-2222-4222-8222-222222222222"
USER_ID = "33333333-3333-4333-8333-333333333333"


def main() -> int:
    parser = argparse.ArgumentParser(description="生成开发用 RSA 密钥对与演示令牌")
    parser.add_argument("--out-dir", required=True, help="密钥输出目录（不要放在仓库内）")
    parser.add_argument("--kid", default="ch3248-dev", help="令牌 header 里的 kid")
    parser.add_argument("--ttl", type=int, default=3600, help="令牌有效期（秒）")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    args = parser.parse_args()

    out_dir = Path(args.out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    private_path = out_dir / "private.pem"
    public_path = out_dir / "public.pem"
    private_path.write_bytes(private_pem)
    public_path.write_bytes(public_pem)
    try:
        os.chmod(private_path, 0o600)
    except OSError:
        pass

    now = int(time.time())
    token = encode_token(
        {"sub": USER_ID, "org_id": ORG_ID, "site_id": SITE_ID, "exp": now + args.ttl, "iat": now},
        private_key=private_pem.decode("ascii"),
        alg="RS256",
        kid=args.kid,
    )
    payload = {
        "TAXONOMY_JWT_PUBLIC_KEY": "@" + str(public_path),
        "TAXONOMY_JWT_KID": args.kid,
        "DEMO_PRIVATE_KEY_PATH": str(private_path),
        "TOKEN": token,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for name, value in payload.items():
            print(f"{name}={value}")
        print("# 私钥仅用于本地签发演示令牌，请勿提交或放进仓库目录", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
