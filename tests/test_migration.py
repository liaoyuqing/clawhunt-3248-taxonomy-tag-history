"""迁移可跑：Alembic 在线升级/回滚 + 离线 DDL 断言。"""
from __future__ import annotations

import io
from contextlib import redirect_stdout
from pathlib import Path

import pytest
import sqlalchemy as sa

ROOT = Path(__file__).resolve().parents[1]

TABLE_NAMES = {"taxonomy_tag", "taxonomy_tag_history"}
TAG_COLUMNS = {
    "id",
    "org_id",
    "site_id",
    "name",
    "definition",
    "parent_id",
    "aliases",
    "version",
    "created_at",
    "created_by",
    "updated_at",
    "deleted_at",
}
HISTORY_COLUMNS = TAG_COLUMNS | {
    "tag_id",
    "before_name",
    "before_definition",
    "before_parent_id",
    "before_aliases",
    "changed_fields",
}


def _config():
    from alembic.config import Config

    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    return config


def _offline_ddl(monkeypatch, url: str) -> str:
    from alembic import command

    monkeypatch.setenv("DATABASE_URL", url)
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        command.upgrade(_config(), "head", sql=True)
    return buffer.getvalue()


def test_migration_offline_postgres_ddl_declares_tables_columns_indexes(monkeypatch):
    ddl = _offline_ddl(monkeypatch, "postgresql+psycopg://taxonomy@db.invalid/taxonomy")

    assert "CREATE TABLE taxonomy_tag (" in ddl
    assert "CREATE TABLE taxonomy_tag_history (" in ddl

    for column in ("id UUID NOT NULL", "org_id UUID NOT NULL", "site_id UUID NOT NULL"):
        assert column in ddl
    assert "name VARCHAR(120) NOT NULL" in ddl
    assert "definition TEXT NOT NULL" in ddl
    assert "parent_id UUID" in ddl
    assert "aliases JSONB NOT NULL" in ddl
    assert "version INTEGER DEFAULT 1 NOT NULL" in ddl
    assert "created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP NOT NULL" in ddl
    assert "created_by VARCHAR(64) NOT NULL" in ddl
    assert "updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP NOT NULL" in ddl
    assert "deleted_at TIMESTAMP WITH TIME ZONE" in ddl
    assert "changed_fields JSONB NOT NULL" in ddl
    assert "before_aliases JSONB NOT NULL" in ddl

    assert "CONSTRAINT pk_taxonomy_tag PRIMARY KEY (id)" in ddl
    assert (
        "CONSTRAINT fk_taxonomy_tag_parent_id FOREIGN KEY(parent_id) "
        "REFERENCES taxonomy_tag (id) ON DELETE SET NULL" in ddl
    )
    assert "CONSTRAINT ck_taxonomy_tag_version_positive CHECK (version >= 1)" in ddl
    assert "CONSTRAINT ck_taxonomy_tag_name_not_empty CHECK (name <> '')" in ddl
    assert (
        "CONSTRAINT fk_taxonomy_tag_history_tag_id FOREIGN KEY(tag_id) "
        "REFERENCES taxonomy_tag (id) ON DELETE CASCADE" in ddl
    )
    assert "CONSTRAINT uq_taxonomy_tag_history_tag_version UNIQUE (tag_id, version)" in ddl

    assert "CREATE INDEX ix_taxonomy_tag_org_site ON taxonomy_tag (org_id, site_id)" in ddl
    assert "CREATE INDEX ix_taxonomy_tag_parent_id ON taxonomy_tag (parent_id)" in ddl
    assert (
        "CREATE UNIQUE INDEX uq_taxonomy_tag_org_site_name_active "
        "ON taxonomy_tag (org_id, site_id, name) WHERE deleted_at IS NULL" in ddl
    )
    assert (
        "CREATE INDEX ix_taxonomy_tag_history_tag_created_at "
        "ON taxonomy_tag_history (tag_id, created_at)" in ddl
    )
    assert "CREATE INDEX ix_taxonomy_tag_history_org_site ON taxonomy_tag_history (org_id, site_id)" in ddl
    assert "INSERT INTO alembic_version (version_num) VALUES ('0001_taxonomy_tag_history')" in ddl


def test_migration_offline_sqlite_ddl_keeps_soft_delete_index(monkeypatch):
    ddl = _offline_ddl(monkeypatch, "sqlite://")
    assert "CREATE TABLE taxonomy_tag (" in ddl
    assert "created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL" in ddl
    assert "deleted_at DATETIME" in ddl
    assert "CREATE UNIQUE INDEX uq_taxonomy_tag_org_site_name_active" in ddl
    assert "WHERE deleted_at IS NULL" in ddl
    assert "aliases JSON NOT NULL" in ddl


def test_migration_sqlite_upgrade_and_downgrade(tmp_path, monkeypatch):
    from alembic import command

    url = "sqlite:///" + (tmp_path / "migrated.db").as_posix()
    monkeypatch.setenv("DATABASE_URL", url)
    command.upgrade(_config(), "head")

    engine = sa.create_engine(url)
    inspector = sa.inspect(engine)
    tables = set(inspector.get_table_names())
    assert TABLE_NAMES <= tables
    assert {column["name"] for column in inspector.get_columns("taxonomy_tag")} == TAG_COLUMNS
    assert {column["name"] for column in inspector.get_columns("taxonomy_tag_history")} == HISTORY_COLUMNS

    index_names = {index["name"] for index in inspector.get_indexes("taxonomy_tag")}
    assert {"ix_taxonomy_tag_org_site", "ix_taxonomy_tag_parent_id"} <= index_names
    assert "uq_taxonomy_tag_org_site_name_active" in index_names

    foreign_keys = inspector.get_foreign_keys("taxonomy_tag")
    assert any(fk["referred_table"] == "taxonomy_tag" and fk["constrained_columns"] == ["parent_id"] for fk in foreign_keys)
    history_fks = inspector.get_foreign_keys("taxonomy_tag_history")
    assert any(fk["referred_table"] == "taxonomy_tag" for fk in history_fks)

    uniques = inspector.get_unique_constraints("taxonomy_tag_history")
    assert any(set(unique["column_names"]) == {"tag_id", "version"} for unique in uniques)
    engine.dispose()

    command.downgrade(_config(), "base")
    engine = sa.create_engine(url)
    remaining = set(sa.inspect(engine).get_table_names())
    engine.dispose()
    assert TABLE_NAMES.isdisjoint(remaining)


def test_models_match_migration(tmp_path, monkeypatch):
    """ORM 元数据与 0001 迁移建出来的表结构一致（列名集合逐表比对）。"""
    from alembic import command

    from app.models import Base

    url = "sqlite:///" + (tmp_path / "parity.db").as_posix()
    monkeypatch.setenv("DATABASE_URL", url)
    command.upgrade(_config(), "head")

    engine = sa.create_engine(url)
    inspector = sa.inspect(engine)
    for table_name, table in Base.metadata.tables.items():
        assert table_name in inspector.get_table_names()
        assert {column.name for column in table.columns} == {
            column["name"] for column in inspector.get_columns(table_name)
        }
    engine.dispose()