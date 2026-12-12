"""FastAPI 应用装配。"""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Engine

from app import __version__
from app.config import Settings, get_settings
from app.db import create_engine_from_url
from app.errors import AppError
from app.routers import taxonomy


def create_app(engine: Engine | None = None, settings: Settings | None = None) -> FastAPI:
    resolved_settings = settings or get_settings()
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

    @application.get("/healthz", tags=["ops"])
    def healthz() -> dict[str, Any]:
        return {"status": "ok", "dialect": resolved_engine.dialect.name, "version": __version__}

    return application
