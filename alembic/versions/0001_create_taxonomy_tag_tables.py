"""建 taxonomy_tag 与 taxonomy_tag_history 两表（含索引、外键、软删除列）

Revision ID: 0001_taxonomy_tag_history
Revises:
Create Date: 2026-12-12
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001_taxonomy_tag_history"
down_revision = None
branch_labels = None
depends_on = None

UUID_TYPE = sa.Uuid(as_uuid=False)
JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "taxonomy_tag",
        sa.Column("id", UUID_TYPE, nullable=False),
        sa.Column("org_id", UUID_TYPE, nullable=False),
        sa.Column("site_id", UUID_TYPE, nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("definition", sa.Text(), nullable=False),
        sa.Column("parent_id", UUID_TYPE, nullable=True),
        sa.Column("aliases", JSON_TYPE, nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_taxonomy_tag"),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["taxonomy_tag.id"],
            name="fk_taxonomy_tag_parent_id",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint("version >= 1", name="ck_taxonomy_tag_version_positive"),
        sa.CheckConstraint("name <> ''", name="ck_taxonomy_tag_name_not_empty"),
    )
    op.create_index("ix_taxonomy_tag_org_site", "taxonomy_tag", ["org_id", "site_id"])
    op.create_index("ix_taxonomy_tag_parent_id", "taxonomy_tag", ["parent_id"])
    op.create_index(
        "uq_taxonomy_tag_org_site_name_active",
        "taxonomy_tag",
        ["org_id", "site_id", "name"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
        sqlite_where=sa.text("deleted_at IS NULL"),
    )

    op.create_table(
        "taxonomy_tag_history",
        sa.Column("id", UUID_TYPE, nullable=False),
        sa.Column("tag_id", UUID_TYPE, nullable=False),
        sa.Column("org_id", UUID_TYPE, nullable=False),
        sa.Column("site_id", UUID_TYPE, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("definition", sa.Text(), nullable=False),
        sa.Column("parent_id", UUID_TYPE, nullable=True),
        sa.Column("aliases", JSON_TYPE, nullable=False),
        sa.Column("before_name", sa.String(length=120), nullable=False),
        sa.Column("before_definition", sa.Text(), nullable=False),
        sa.Column("before_parent_id", UUID_TYPE, nullable=True),
        sa.Column("before_aliases", JSON_TYPE, nullable=False),
        sa.Column("changed_fields", JSON_TYPE, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_taxonomy_tag_history"),
        sa.ForeignKeyConstraint(
            ["tag_id"],
            ["taxonomy_tag.id"],
            name="fk_taxonomy_tag_history_tag_id",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("tag_id", "version", name="uq_taxonomy_tag_history_tag_version"),
    )
    op.create_index(
        "ix_taxonomy_tag_history_tag_created_at",
        "taxonomy_tag_history",
        ["tag_id", "created_at"],
    )
    op.create_index("ix_taxonomy_tag_history_org_site", "taxonomy_tag_history", ["org_id", "site_id"])


def downgrade() -> None:
    op.drop_index("ix_taxonomy_tag_history_org_site", table_name="taxonomy_tag_history")
    op.drop_index("ix_taxonomy_tag_history_tag_created_at", table_name="taxonomy_tag_history")
    op.drop_table("taxonomy_tag_history")
    op.drop_index("uq_taxonomy_tag_org_site_name_active", table_name="taxonomy_tag")
    op.drop_index("ix_taxonomy_tag_parent_id", table_name="taxonomy_tag")
    op.drop_index("ix_taxonomy_tag_org_site", table_name="taxonomy_tag")
    op.drop_table("taxonomy_tag")
