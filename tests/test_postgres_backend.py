"""PG16 专属用例：未设置 TEST_DATABASE_URL 时整体 skip。

表建在独立 schema ch3248_test 中，跑完即删，不与同库其它对象冲突。
"""
from __future__ import annotations

import threading

import pytest
import sqlalchemy as sa
from conftest import ORG_ID, PG_SCHEMA, SITE_ID, USER_ID, create_tag, headers, patch_tag
from sqlalchemy import text

from app.db import run_write
from app.deps import Principal
from app.errors import VersionConflictError
from app.schemas import TagUpdate
from app.service import update_tag

pytestmark = pytest.mark.postgres


def test_pg_migration_uses_native_uuid_jsonb_and_timestamptz(pg_engine):
    with pg_engine.connect() as connection:
        rows = connection.execute(
            text(
                "select column_name, udt_name, is_nullable from information_schema.columns "
                "where table_schema = :schema and table_name = 'taxonomy_tag'"
            ),
            {"schema": PG_SCHEMA},
        ).all()
    types = {row[0]: row[1] for row in rows}
    nullables = {row[0]: row[2] for row in rows}
    assert types["id"] == "uuid"
    assert types["org_id"] == "uuid"
    assert types["parent_id"] == "uuid"
    assert types["aliases"] == "jsonb"
    assert types["created_at"] == "timestamptz"
    assert nullables["deleted_at"] == "YES"

    with pg_engine.connect() as connection:
        index_rows = connection.execute(
            text("select indexname from pg_indexes where schemaname = :schema"), {"schema": PG_SCHEMA}
        ).all()
    index_names = {row[0] for row in index_rows}
    assert "uq_taxonomy_tag_org_site_name_active" in index_names
    assert "ix_taxonomy_tag_history_tag_created_at" in index_names

    with pg_engine.connect() as connection:
        version_num = connection.execute(text("select version_num from alembic_version")).scalar()
    assert version_num == "0001_taxonomy_tag_history"


def test_pg_full_version_flow_and_snapshot(pg_client):
    tag_id = create_tag(pg_client, name="PG标签V1", definition="PG定义V1", aliases=["别名一"])
    for expected, name, definition in ((1, "PG标签V2", "PG定义V2"), (2, "PG标签V3", "PG定义V3"), (3, "PG标签V4", "PG定义V4")):
        response = patch_tag(pg_client, tag_id, expected_version=expected, name=name, definition=definition)
        assert response.status_code == 200, response.text

    current = pg_client.get(f"/api/taxonomy/tags/{tag_id}", headers=headers()).json()
    assert current["version"] == 4
    assert current["name"] == "PG标签V4"

    history = pg_client.get(f"/api/taxonomy/tags/{tag_id}/history", headers=headers()).json()
    assert history["total"] == 3
    assert [item["version"] for item in history["items"]] == [4, 3, 2]
    assert history["items"][0]["changed_by"] == USER_ID

    snapshot = pg_client.get(f"/api/taxonomy/tags/{tag_id}?version=2", headers=headers()).json()
    assert snapshot["version"] == 2
    assert snapshot["name"] == "PG标签V2"
    assert snapshot["definition"] == "PG定义V2"
    assert snapshot["aliases"] == ["别名一"]


def test_pg_concurrent_writers_serialized_by_row_lock(pg_client, pg_engine):
    tag_id = create_tag(pg_client, name="PG并发标签")
    principal = Principal(org_id=ORG_ID, site_id=SITE_ID, user_id=USER_ID)

    def attempt(name: str):
        payload = TagUpdate(name=name, expected_version=1)
        try:
            outcome = run_write(
                pg_engine,
                lambda session: update_tag(
                    session,
                    tag_id=tag_id,
                    principal=principal,
                    payload=payload,
                    expected_version=1,
                ),
            )
            return ("ok", outcome.view.version)
        except VersionConflictError as exc:
            return ("conflict", str(exc))

    barrier = threading.Barrier(2)
    results: dict[str, tuple[str, object]] = {}
    lock = threading.Lock()

    def worker(name: str) -> None:
        barrier.wait(timeout=10)
        result = attempt(name)
        with lock:
            results[name] = result

    threads = [threading.Thread(target=worker, args=(name,)) for name in ("PG并发A", "PG并发B")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert sorted(kind for kind, _ in results.values()) == ["conflict", "ok"], results
    current = pg_client.get(f"/api/taxonomy/tags/{tag_id}", headers=headers()).json()
    assert current["version"] == 2
    history = pg_client.get(f"/api/taxonomy/tags/{tag_id}/history", headers=headers()).json()
    assert history["total"] == 1


def test_pg_soft_delete_hides_tag(pg_client):
    tag_id = create_tag(pg_client, name="PG软删除标签")
    assert pg_client.delete(f"/api/taxonomy/tags/{tag_id}", headers=headers()).status_code == 200
    assert pg_client.get(f"/api/taxonomy/tags/{tag_id}", headers=headers()).status_code == 404
    with pg_engine_session(pg_client) as session:
        row = session.execute(
            text("select deleted_at from taxonomy_tag where id = :id"), {"id": tag_id}
        ).one()
        assert row[0] is not None


class pg_engine_session:
    """从 TestClient 上拿到引擎，避免测试里再建一套连接。"""

    def __init__(self, client):
        self._client = client
        self._session = None

    def __enter__(self):
        self._session = sa.orm.Session(self._client.app.state.engine)
        return self._session

    def __exit__(self, *exc_info):
        self._session.close()
        return False
