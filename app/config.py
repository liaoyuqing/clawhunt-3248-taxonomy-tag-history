"""运行配置：只从环境变量读取，不落任何配置文件。"""
from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_DATABASE_URL = "sqlite:///./taxonomy_tag.db"
TRUE_VALUES = {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    database_url: str
    sql_echo: bool
    history_page_size: int
    jwt_public_key: str = ""
    jwt_kid: str = ""
    allow_hs256: bool = False
    jwt_secret: str = ""


def get_settings() -> Settings:
    """读取环境变量。公钥缺失且未开 HS256 开发模式时返回空串，由 create_app 拒绝启动。"""
    return Settings(
        database_url=os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL),
        sql_echo=os.environ.get("SQL_ECHO", "0").strip() == "1",
        history_page_size=int(os.environ.get("HISTORY_PAGE_SIZE", "100")),
        jwt_public_key=os.environ.get("TAXONOMY_JWT_PUBLIC_KEY", "").strip(),
        jwt_kid=os.environ.get("TAXONOMY_JWT_KID", "").strip(),
        allow_hs256=os.environ.get("TAXONOMY_ALLOW_HS256", "0").strip().lower() in TRUE_VALUES,
        jwt_secret=os.environ.get("TAXONOMY_JWT_SECRET", "").strip(),
    )
