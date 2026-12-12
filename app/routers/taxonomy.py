"""标签版本与历史接口。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Query, Request, Response

from app import schemas, service
from app.db import run_read, run_write
from app.deps import Caller, get_caller
from app.errors import InvalidVersionError, NotFoundError

router = APIRouter(prefix="/api/taxonomy/tags", tags=["taxonomy"])


def _tag_id(raw: str) -> str:
    """路径里的 id 必须是 UUID；不是 UUID 的 id 一定不存在，按 404 处理。"""
    try:
        value = schemas.canonical_uuid(raw)
    except ValueError as exc:
        raise NotFoundError("标签不存在或已删除") from exc
    if not value:
        raise NotFoundError("标签不存在或已删除")
    return value


def _engine(request: Request):
    return request.app.state.engine


def _parse_if_match(raw: str | None) -> int | None:
    """If-Match: "3" / W/"3" / 3 都接受；* 表示不校验版本。"""
    if raw is None:
        return None
    text = raw.strip()
    if not text:
        return None
    if text == "*":
        return None
    if text.upper().startswith("W/"):
        text = text[2:].strip()
    text = text.strip('"').strip()
    try:
        value = int(text)
    except ValueError as exc:
        raise InvalidVersionError("If-Match 必须是正整数版本号") from exc
    if value < 1:
        raise InvalidVersionError("If-Match 必须是正整数版本号")
    return value


@router.post("", response_model=schemas.TagView, status_code=201)
def create_tag(
    payload: schemas.TagCreate,
    request: Request,
    caller: Caller = Depends(get_caller),
) -> schemas.TagView:
    return run_write(
        _engine(request),
        lambda session: service.create_tag(
            session,
            org_id=caller.org_id,
            site_id=caller.site_id,
            user_id=caller.user_id,
            payload=payload,
        ),
    )


@router.get("/{tag_id}/history", response_model=schemas.HistoryResponse)
def get_tag_history(
    tag_id: str,
    request: Request,
    limit: int | None = Query(default=None, ge=1, le=500, description="默认取配置 HISTORY_PAGE_SIZE"),
    offset: int = Query(default=0, ge=0),
    caller: Caller = Depends(get_caller),
) -> schemas.HistoryResponse:
    engine = _engine(request)
    page_size = limit if limit is not None else request.app.state.settings.history_page_size
    return run_read(
        engine,
        lambda session: service.list_history(
            session,
            tag_id=_tag_id(tag_id),
            org_id=caller.org_id,
            limit=page_size,
            offset=offset,
        ),
    )


@router.get("/{tag_id}", response_model=schemas.TagView)
def get_tag(
    tag_id: str,
    request: Request,
    version: int | None = Query(default=None, ge=1, description="不传返回当前版本，传则返回该版本快照"),
    caller: Caller = Depends(get_caller),
) -> schemas.TagView:
    engine = _engine(request)
    resolved = _tag_id(tag_id)
    if version is None:
        return run_read(engine, lambda session: service.get_tag_view(session, tag_id=resolved, org_id=caller.org_id))
    return run_read(
        engine,
        lambda session: service.resolve_snapshot(
            session, tag_id=resolved, org_id=caller.org_id, version=version
        ),
    )


@router.patch("/{tag_id}", response_model=schemas.TagUpdateResponse)
def update_tag(
    tag_id: str,
    payload: schemas.TagUpdate,
    request: Request,
    if_match: str | None = Header(default=None, alias="If-Match"),
    caller: Caller = Depends(get_caller),
) -> schemas.TagUpdateResponse:
    engine = _engine(request)
    resolved = _tag_id(tag_id)
    expected = payload.expected_version
    header_expected = _parse_if_match(if_match)
    if header_expected is not None:
        if expected is not None and expected != header_expected:
            raise InvalidVersionError("expected_version 与 If-Match 不一致")
        expected = header_expected
    outcome = run_write(
        engine,
        lambda session: service.update_tag(
            session,
            tag_id=resolved,
            org_id=caller.org_id,
            user_id=caller.user_id,
            payload=payload,
            expected_version=expected,
        ),
    )
    return outcome.view


@router.delete("/{tag_id}", response_model=schemas.DeleteResponse)
def delete_tag(
    tag_id: str,
    request: Request,
    caller: Caller = Depends(get_caller),
) -> schemas.DeleteResponse:
    engine = _engine(request)
    return run_write(
        engine,
        lambda session: service.delete_tag(session, tag_id=_tag_id(tag_id), org_id=caller.org_id),
    )
