"""SQLAlchemy 2.0 模型：标签主表与版本历史表。

统一约定：id 为 UUID，业务表都带 org_id / site_id / created_at / created_by /
updated_at / deleted_at（软删除）。历史行保存「变更后」快照（name、definition、
parent_id、aliases、version），并额外保存 before_* 四列与 changed_fields，
因此任意 version 都能还原出当时的完整快照。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# 别名列表：PostgreSQL 用 JSONB，SQLite 用 JSON（以文本存储）。
JSON_TYPE = sa.JSON().with_variant(JSONB(), "postgresql")
# PostgreSQL 原生 UUID，SQLite 渲染为 CHAR(32)，Python 侧统一是 str。
UUID_TYPE = sa.Uuid(as_uuid=False)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class AuditColumns:
    """统一审计列，两个业务表共用。"""

    org_id: Mapped[str] = mapped_column(UUID_TYPE, nullable=False)
    site_id: Mapped[str] = mapped_column(UUID_TYPE, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, default=utcnow, server_default=sa.text("CURRENT_TIMESTAMP")
    )
    created_by: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    )
    deleted_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)


class TaxonomyTag(AuditColumns, Base):
    __tablename__ = "taxonomy_tag"

    id: Mapped[str] = mapped_column(UUID_TYPE, primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(sa.String(120), nullable=False)
    definition: Mapped[str] = mapped_column(sa.Text, nullable=False, default="")
    parent_id: Mapped[str | None] = mapped_column(UUID_TYPE, nullable=True)
    aliases: Mapped[list[str]] = mapped_column(JSON_TYPE, nullable=False, default=list)
    version: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=1, server_default=sa.text("1"))

    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["parent_id"], ["taxonomy_tag.id"], name="fk_taxonomy_tag_parent_id", ondelete="SET NULL"
        ),
        sa.CheckConstraint("version >= 1", name="ck_taxonomy_tag_version_positive"),
        sa.CheckConstraint("name <> ''", name="ck_taxonomy_tag_name_not_empty"),
        sa.Index("ix_taxonomy_tag_org_site", "org_id", "site_id"),
        sa.Index("ix_taxonomy_tag_parent_id", "parent_id"),
        sa.Index(
            "uq_taxonomy_tag_org_site_name_active",
            "org_id",
            "site_id",
            "name",
            unique=True,
            postgresql_where=sa.text("deleted_at IS NULL"),
            sqlite_where=sa.text("deleted_at IS NULL"),
        ),
    )


class TaxonomyTagHistory(AuditColumns, Base):
    __tablename__ = "taxonomy_tag_history"

    id: Mapped[str] = mapped_column(UUID_TYPE, primary_key=True, default=new_uuid)
    tag_id: Mapped[str] = mapped_column(UUID_TYPE, nullable=False)
    version: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    name: Mapped[str] = mapped_column(sa.String(120), nullable=False)
    definition: Mapped[str] = mapped_column(sa.Text, nullable=False, default="")
    parent_id: Mapped[str | None] = mapped_column(UUID_TYPE, nullable=True)
    aliases: Mapped[list[str]] = mapped_column(JSON_TYPE, nullable=False, default=list)
    before_name: Mapped[str] = mapped_column(sa.String(120), nullable=False)
    before_definition: Mapped[str] = mapped_column(sa.Text, nullable=False, default="")
    before_parent_id: Mapped[str | None] = mapped_column(UUID_TYPE, nullable=True)
    before_aliases: Mapped[list[str]] = mapped_column(JSON_TYPE, nullable=False, default=list)
    changed_fields: Mapped[list[str]] = mapped_column(JSON_TYPE, nullable=False, default=list)

    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["tag_id"], ["taxonomy_tag.id"], name="fk_taxonomy_tag_history_tag_id", ondelete="CASCADE"
        ),
        sa.UniqueConstraint("tag_id", "version", name="uq_taxonomy_tag_history_tag_version"),
        sa.Index("ix_taxonomy_tag_history_tag_created_at", "tag_id", "created_at"),
        sa.Index("ix_taxonomy_tag_history_org_site", "org_id", "site_id"),
    )
