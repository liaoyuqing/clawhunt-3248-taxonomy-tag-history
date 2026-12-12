"""FastAPI 应用装配。"""
from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import Engine

from app import __version__
from app.config import Settings, get_settings
from app.db import create_engine_from_url
from app.errors import AppError
from app.routers import taxonomy

logger = logging.getLogger("app.main")
MIN_SECRET_LENGTH = 16


def _resolve_public_key(raw: str) -> str:
    """公钥既可以写成 PEM 原文，也可以写成 @/path/to/pub.pem（方便本地与 CI）。"""
    value = raw.strip()
    if value.startswith("@"):
        return Path(value[1:]).read_text(encoding="utf-8").strip()
    return value


def create_app(engine: Engine | None = None, settings: Settings | None = None) -> FastAPI:
    resolved_settings = settings or get_settings()
    public_key = _resolve_public_key(resolved_settings.jwt_public_key)
    if public_key:
        from cryptography.hazmat.primitives import serialization

        try:
            serialization.load_pem_public_key(public_key.encode("utf-8"))
        except (ValueError, TypeError) as exc:
            raise RuntimeError("TAXONOMY_JWT_PUBLIC_KEY 不是合法 PEM 公钥，拒绝启动") from exc
    elif resolved_settings.allow_hs256:
        if len(resolved_settings.jwt_secret) < MIN_SECRET_LENGTH:
            raise RuntimeError("HS256 开发模式需要 TAXONOMY_JWT_SECRET 且长度不少于 16 个字符，拒绝启动")
        logger.warning(
            "[warn] HS256 dev mode：对称密钥仅限本地开发，生产必须配置 TAXONOMY_JWT_PUBLIC_KEY"
        )
    else:
        raise RuntimeError(
            "缺少环境变量 TAXONOMY_JWT_PUBLIC_KEY（PEM 公钥），拒绝启动："
            "验签方只持公钥，私钥由签发服务保管；本地开发可用 TAXONOMY_ALLOW_HS256=1 + TAXONOMY_JWT_SECRET"
        )
    resolved_settings = replace(resolved_settings, jwt_public_key=public_key)

    resolved_engine = engine or create_engine_from_url(
        resolved_settings.database_url, echo=resolved_settings.sql_echo
    )
    application = FastAPI(
        title="Taxonomy tag versioning API",
        version=__version__,
        description="标签字典的版本递增、变更历史与历史快照查询。",
    )
    application.state.engine = resolved_engine
    application.state.settings = resolved_settings
    application.include_router(taxonomy.router)

    @application.exception_handler(AppError)
    async def app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": {"code": exc.code, "message": exc.message}},
        )

    @application.exception_handler(RequestValidationError)
    async def validation_error_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "detail": {
                    "code": "validation_error",
                    "message": "请求参数校验失败，未进入业务查询",
                    "errors": jsonable_encoder(exc.errors()),
                }
            },
        )

    @application.get("/healthz", tags=["ops"])
    def healthz() -> dict[str, Any]:
        return {"status": "ok", "dialect": resolved_engine.dialect.name, "version": __version__}

    return application
