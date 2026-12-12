"""调用方身份解析（鉴权工单未就绪时的桩）。

约定：网关注入 X-Org-Id / X-Site-Id / X-User-Id 三个请求头，值为 UUID。
接入统一鉴权后，把 get_caller 换成从令牌解析即可，业务层无需改动。
"""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import Header

from app.errors import IdentityError
from app.schemas import canonical_uuid


@dataclass(frozen=True)
class Caller:
    org_id: str
    site_id: str
    user_id: str


def get_caller(
    x_org_id: str | None = Header(default=None, alias="X-Org-Id"),
    x_site_id: str | None = Header(default=None, alias="X-Site-Id"),
    x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> Caller:
    missing = [
        name
        for name, value in (("X-Org-Id", x_org_id), ("X-Site-Id", x_site_id), ("X-User-Id", x_user_id))
        if value is None or not value.strip()
    ]
    if missing:
        raise IdentityError("缺少请求头: " + ", ".join(missing))
    try:
        org_id = canonical_uuid(x_org_id)
        site_id = canonical_uuid(x_site_id)
        user_id = canonical_uuid(x_user_id)
    except ValueError as exc:
        raise IdentityError("请求头不是合法 UUID: " + str(exc), status_code=422, code="invalid_identity") from exc
    assert org_id is not None and site_id is not None and user_id is not None
    return Caller(org_id=org_id, site_id=site_id, user_id=user_id)
