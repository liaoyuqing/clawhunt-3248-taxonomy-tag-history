"""业务逻辑：版本递增、历史写入、快照回溯。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import schemas
from app.deps import Principal
from app.errors import (
    HasChildrenError,
    InvalidParentError,
    InvalidVersionError,
    NameConflictError,
    NotFoundError,
    VersionConflictError,
    VersionNotFoundError,
)
from app.models import TaxonomyTag, TaxonomyTagHistory, utcnow

CHANGEABLE_FIELDS = ("name", "definition", "parent_id", "aliases")


@dataclass(frozen=True)
class UpdateOutcome:
    tag: TaxonomyTag
    view: schemas.TagUpdateResponse
    changed_fields: tuple[str, ...]


def _snapshot(tag: TaxonomyTag) -> dict[str, Any]:
    return {
        "name": tag.name,
        "definition": tag.definition,
        "parent_id": tag.parent_id,
        "aliases": list(tag.aliases or []),
    }


def _load_tag(session: Session, tag_id: str, principal: Principal) -> TaxonomyTag:
    tag = session.get(TaxonomyTag, tag_id)
    # 跨组织与不存在返回同一个 404：不泄露别家标签是否存在。
    if tag is None or tag.deleted_at is not None or tag.org_id != principal.org_id:
        raise NotFoundError("标签不存在或已删除")
    return tag


def _last_history_author(session: Session, tag_id: str) -> str | None:
    stmt = (
        select(TaxonomyTagHistory.created_by)
        .where(TaxonomyTagHistory.tag_id == tag_id)
        .order_by(TaxonomyTagHistory.version.desc())
        .limit(1)
    )
    return session.execute(stmt).scalar_one_or_none()


def _current_view(tag: TaxonomyTag, *, last_author: str | None = None) -> schemas.TagView:
    return schemas.TagView(
        id=tag.id,
        org_id=tag.org_id,
        site_id=tag.site_id,
        version=tag.version,
        name=tag.name,
        definition=tag.definition,
        parent_id=tag.parent_id,
        aliases=list(tag.aliases or []),
        is_current=True,
        changed_at=tag.updated_at,
        changed_by=last_author or tag.created_by,
        created_at=tag.created_at,
        created_by=tag.created_by,
        updated_at=tag.updated_at,
        deleted_at=tag.deleted_at,
    )


def _assert_name_free(
    session: Session, org_id: str, site_id: str, name: str, *, tag_id: str | None = None
) -> None:
    stmt = select(TaxonomyTag.id).where(
        TaxonomyTag.org_id == org_id,
        TaxonomyTag.site_id == site_id,
        TaxonomyTag.name == name,
        TaxonomyTag.deleted_at.is_(None),
    )
    if tag_id is not None:
        stmt = stmt.where(TaxonomyTag.id != tag_id)
    if session.execute(stmt).first() is not None:
        raise NameConflictError("同一组织与站点下已存在同名标签")


def _validate_parent(
    session: Session, org_id: str, site_id: str, parent_id: str, *, tag_id: str | None
) -> None:
    if tag_id is not None and parent_id == tag_id:
        raise InvalidParentError("上级标签不能是自身")
    node = session.get(TaxonomyTag, parent_id)
    if node is None or node.deleted_at is not None:
        raise InvalidParentError("上级标签不存在")
    if node.org_id != org_id:
        raise InvalidParentError("上级标签不属于当前组织")
    if node.site_id != site_id:
        raise InvalidParentError("上级标签不属于同一站点")
    seen = {parent_id}
    current = node
    for _ in range(64):
        if current.parent_id is None:
            return
        if tag_id is not None and current.parent_id == tag_id:
            raise InvalidParentError("上级链会形成环")
        if current.parent_id in seen:
            raise InvalidParentError("上级链中存在环")
        seen.add(current.parent_id)
        parent = session.get(TaxonomyTag, current.parent_id)
        if parent is None:
            return
        current = parent
    raise InvalidParentError("标签层级过深")


def _translate_integrity(exc: IntegrityError) -> Exception:
    text = str(getattr(exc, "orig", exc)).lower()
    if "uq_taxonomy_tag_org_site_name_active" in text or ("unique" in text and "name" in text):
        return NameConflictError("同一组织与站点下已存在同名标签")
    if "uq_taxonomy_tag_history_tag_version" in text:
        return VersionConflictError("该版本已被并发写入，请重试")
    return exc


def create_tag(
    session: Session, *, principal: Principal, payload: schemas.TagCreate
) -> schemas.TagView:
    org_id, site_id, user_id = principal.org_id, principal.site_id, principal.user_id
    _assert_name_free(session, org_id, site_id, payload.name)
    if payload.parent_id is not None:
        _validate_parent(session, org_id, site_id, payload.parent_id, tag_id=None)
    now = utcnow()
    tag = TaxonomyTag(
        org_id=org_id,
        site_id=site_id,
        name=payload.name,
        definition=payload.definition,
        parent_id=payload.parent_id,
        aliases=list(payload.aliases),
        version=1,
        created_by=user_id,
        created_at=now,
        updated_at=now,
    )
    session.add(tag)
    try:
        session.flush()
    except IntegrityError as exc:
        raise _translate_integrity(exc) from exc
    return _current_view(tag)


def update_tag(
    session: Session,
    *,
    tag_id: str,
    principal: Principal,
    payload: schemas.TagUpdate,
    expected_version: int | None,
) -> UpdateOutcome:
    stmt = select(TaxonomyTag).where(TaxonomyTag.id == tag_id).with_for_update()
    tag = session.execute(stmt).scalar_one_or_none()
    if tag is None or tag.deleted_at is not None or tag.org_id != principal.org_id:
        raise NotFoundError("标签不存在或已删除")

    base_version = tag.version if expected_version is None else expected_version
    if base_version != tag.version:
        raise VersionConflictError(f"版本冲突：当前版本为 {tag.version}，请求基于 {base_version}")

    before = _snapshot(tag)
    after = dict(before)
    fields_set = payload.model_fields_set
    if "name" in fields_set:
        assert payload.name is not None
        after["name"] = payload.name
    if "definition" in fields_set:
        assert payload.definition is not None
        after["definition"] = payload.definition
    if "parent_id" in fields_set:
        after["parent_id"] = payload.parent_id
    if "aliases" in fields_set:
        assert payload.aliases is not None
        after["aliases"] = list(payload.aliases)

    changed = tuple(field for field in CHANGEABLE_FIELDS if after[field] != before[field])
    if not changed:
        return UpdateOutcome(
            tag=tag,
            view=schemas.TagUpdateResponse(**_current_view(tag).model_dump(), changed_fields=[]),
            changed_fields=(),
        )

    if after["name"] != before["name"]:
        _assert_name_free(session, tag.org_id, tag.site_id, after["name"], tag_id=tag.id)
    if after["parent_id"] != before["parent_id"] and after["parent_id"] is not None:
        _validate_parent(session, tag.org_id, tag.site_id, after["parent_id"], tag_id=tag.id)

    next_version = tag.version + 1
    now = utcnow()
    result = session.execute(
        sa.update(TaxonomyTag)
        .where(
            TaxonomyTag.id == tag.id,
            TaxonomyTag.version == base_version,
            TaxonomyTag.deleted_at.is_(None),
        )
        .values(
            name=after["name"],
            definition=after["definition"],
            parent_id=after["parent_id"],
            aliases=after["aliases"],
            version=next_version,
            updated_at=now,
        )
    )
    if result.rowcount != 1:
        raise VersionConflictError(f"版本冲突：标签已被并发修改，当前请求基于版本 {base_version}")

    history = TaxonomyTagHistory(
        tag_id=tag.id,
        org_id=tag.org_id,
        site_id=tag.site_id,
        version=next_version,
        name=after["name"],
        definition=after["definition"],
        parent_id=after["parent_id"],
        aliases=after["aliases"],
        before_name=before["name"],
        before_definition=before["definition"],
        before_parent_id=before["parent_id"],
        before_aliases=before["aliases"],
        changed_fields=list(changed),
        created_at=now,
        created_by=principal.user_id,
        updated_at=now,
    )
    session.add(history)
    try:
        session.flush()
    except IntegrityError as exc:
        raise _translate_integrity(exc) from exc
    session.refresh(tag)
    view = schemas.TagUpdateResponse(**_current_view(tag).model_dump(), changed_fields=list(changed))
    return UpdateOutcome(tag=tag, view=view, changed_fields=changed)


def get_tag_view(session: Session, *, tag_id: str, principal: Principal) -> schemas.TagView:
    tag = _load_tag(session, tag_id, principal)
    return _current_view(tag, last_author=_last_history_author(session, tag.id))


def resolve_snapshot(
    session: Session, *, tag_id: str, principal: Principal, version: int
) -> schemas.TagView:
    tag = _load_tag(session, tag_id, principal)
    # 路由层已用 Query(ge=1, le=2**31-1) 挡掉非整数/0/负数/超大值，这里再做一次业务边界，
    # 并显式 int() 转换，确保进入 SQL 过滤的一定是已校验的整数。
    version = int(version)
    if version < 1 or version > tag.version:
        raise InvalidVersionError(f"version 必须在 1 到 {tag.version} 之间")
    if version == tag.version:
        return _current_view(tag, last_author=_last_history_author(session, tag.id))

    row = session.execute(
        select(TaxonomyTagHistory).where(
            TaxonomyTagHistory.tag_id == tag.id, TaxonomyTagHistory.version == version
        )
    ).scalar_one_or_none()
    if row is not None:
        return schemas.TagView(
            id=tag.id,
            org_id=tag.org_id,
            site_id=tag.site_id,
            version=row.version,
            name=row.name,
            definition=row.definition,
            parent_id=row.parent_id,
            aliases=list(row.aliases or []),
            is_current=False,
            changed_at=row.created_at,
            changed_by=row.created_by,
            created_at=tag.created_at,
            created_by=tag.created_by,
            updated_at=tag.updated_at,
            deleted_at=tag.deleted_at,
        )

    if version == 1:
        oldest = session.execute(
            select(TaxonomyTagHistory)
            .where(TaxonomyTagHistory.tag_id == tag.id)
            .order_by(TaxonomyTagHistory.version.asc())
            .limit(1)
        ).scalar_one_or_none()
        if oldest is not None:
            return schemas.TagView(
                id=tag.id,
                org_id=tag.org_id,
                site_id=tag.site_id,
                version=1,
                name=oldest.before_name,
                definition=oldest.before_definition,
                parent_id=oldest.before_parent_id,
                aliases=list(oldest.before_aliases or []),
                is_current=False,
                changed_at=tag.created_at,
                changed_by=tag.created_by,
                created_at=tag.created_at,
                created_by=tag.created_by,
                updated_at=tag.updated_at,
                deleted_at=tag.deleted_at,
            )

    raise VersionNotFoundError(f"版本 {version} 的快照不存在")


def list_history(
    session: Session, *, tag_id: str, principal: Principal, limit: int, offset: int
) -> schemas.HistoryResponse:
    tag = _load_tag(session, tag_id, principal)
    total = session.execute(
        select(sa.func.count()).select_from(TaxonomyTagHistory).where(TaxonomyTagHistory.tag_id == tag.id)
    ).scalar_one()
    rows = (
        session.execute(
            select(TaxonomyTagHistory)
            .where(TaxonomyTagHistory.tag_id == tag.id)
            .order_by(TaxonomyTagHistory.created_at.desc(), TaxonomyTagHistory.version.desc())
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    items = [
        schemas.HistoryItem(
            id=row.id,
            tag_id=row.tag_id,
            version=row.version,
            name=row.name,
            definition=row.definition,
            parent_id=row.parent_id,
            aliases=list(row.aliases or []),
            before_name=row.before_name,
            before_definition=row.before_definition,
            before_parent_id=row.before_parent_id,
            before_aliases=list(row.before_aliases or []),
            changed_fields=list(row.changed_fields or []),
            changed_at=row.created_at,
            changed_by=row.created_by,
        )
        for row in rows
    ]
    return schemas.HistoryResponse(
        tag_id=tag.id, current_version=tag.version, total=int(total), items=items
    )


def delete_tag(session: Session, *, tag_id: str, principal: Principal) -> schemas.DeleteResponse:
    tag = _load_tag(session, tag_id, principal)
    children = session.execute(
        select(sa.func.count())
        .select_from(TaxonomyTag)
        .where(TaxonomyTag.parent_id == tag.id, TaxonomyTag.deleted_at.is_(None))
    ).scalar_one()
    if int(children) > 0:
        raise HasChildrenError("存在未删除的子标签，请先处理子标签")
    now = utcnow()
    tag.deleted_at = now
    tag.updated_at = now
    session.flush()
    return schemas.DeleteResponse(id=tag.id, deleted_at=now)
