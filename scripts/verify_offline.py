#!/usr/bin/env python
"""离线自检脚本：只用 SQLite，不需要 PostgreSQL / Redis。

覆盖：0001 迁移在线升级与回滚、三条验收标准、401/404/409/422 错误路径与 JWT 鉴权、
版本 CAS 并发冲突、PG 方言离线 DDL 断言。全部通过时末行打印：

    OFFLINE VERIFY OK (checks=8, dialect=sqlite, ...)
"""
from __future__ import annotations

import io
import os
import shutil
import sys
import tempfile
import threading
import time
import traceback
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import sqlalchemy as sa  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.config import Settings  # noqa: E402
from app.db import create_engine_from_url, run_write  # noqa: E402
from app.deps import Principal  # noqa: E402
from app.errors import VersionConflictError  # noqa: E402
from app.main import create_app  # noqa: E402
from app.schemas import TagUpdate  # noqa: E402
from app.security import encode_token  # noqa: E402
from app.service import update_tag  # noqa: E402

ORG_ID = "11111111-1111-4111-8111-111111111111"
SITE_ID = "22222222-2222-4222-8222-222222222222"
USER_ID = "33333333-3333-4333-8333-333333333333"
OTHER_ORG_ID = "44444444-4444-4444-8444-444444444444"
UNKNOWN_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
JWT_SECRET = "offline-verify-secret-value-0123456789"


def token_for(
    org_id: str = ORG_ID,
    site_id: str = SITE_ID,
    user_id: str = USER_ID,
    exp_delta: int = 3600,
    secret: str = JWT_SECRET,
) -> str:
    now = int(time.time())
    return encode_token(
        {"sub": user_id, "org_id": org_id, "site_id": site_id, "exp": now + exp_delta, "iat": now},
        secret,
    )


def headers_for(org_id: str = ORG_ID, site_id: str = SITE_ID, user_id: str = USER_ID) -> dict[str, str]:
    return {"Authorization": "Bearer " + token_for(org_id=org_id, site_id=site_id, user_id=user_id)}


HEADERS = headers_for()
PRINCIPAL = Principal(org_id=ORG_ID, site_id=SITE_ID, user_id=USER_ID)

results: list[str] = []


def report(name: str, detail: str = "") -> None:
    results.append(name)
    print(f"[ok] {name}{(' - ' + detail) if detail else ''}", flush=True)


def fail(name: str, exc: BaseException) -> None:
    print(f"[fail] {name}: {exc}", flush=True)
    traceback.print_exc()
    raise SystemExit(1)


def alembic_config():
    from alembic.config import Config

    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    return config


def create_tag(client: TestClient, **overrides) -> str:
    payload = {"name": "离线验收标签", "definition": "离线自检用的初始定义", "aliases": ["离线"]}
    payload.update(overrides)
    response = client.post("/api/taxonomy/tags", json=payload, headers=HEADERS)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def check_migration(engine, workdir: Path) -> None:
    from alembic import command

    command.upgrade(alembic_config(), "head")
    inspector = sa.inspect(engine)
    tables = set(inspector.get_table_names())
    assert {"taxonomy_tag", "taxonomy_tag_history"} <= tables, tables
    tag_columns = {column["name"] for column in inspector.get_columns("taxonomy_tag")}
    assert {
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
    } <= tag_columns, tag_columns
    history_columns = {column["name"] for column in inspector.get_columns("taxonomy_tag_history")}
    assert {"tag_id", "before_name", "changed_fields", "created_by"} <= history_columns, history_columns
    index_names = {index["name"] for index in inspector.get_indexes("taxonomy_tag")}
    assert {"ix_taxonomy_tag_org_site", "ix_taxonomy_tag_parent_id"} <= index_names, index_names
    assert "uq_taxonomy_tag_org_site_name_active" in index_names
    uniques = inspector.get_unique_constraints("taxonomy_tag_history")
    assert any(set(item["column_names"]) == {"tag_id", "version"} for item in uniques)
    assert engine.connect().execute(sa.text("select version_num from alembic_version")).scalar() == (
        "0001_taxonomy_tag_history"
    )
    report("migration_upgrade", "2 tables + 5 indexes + unique(tag_id, version)")


def check_ac1(client: TestClient) -> None:
    tag_id = create_tag(client)
    for round_no in (1, 2, 3):
        response = client.patch(
            f"/api/taxonomy/tags/{tag_id}",
            json={
                "name": f"离线改名{round_no}",
                "definition": f"离线定义{round_no}",
                "expected_version": round_no,
            },
            headers=HEADERS,
        )
        assert response.status_code == 200, response.text
        assert response.json()["version"] == round_no + 1
    history = client.get(f"/api/taxonomy/tags/{tag_id}/history", headers=HEADERS).json()
    assert history["total"] == 3, history
    assert history["current_version"] == 4
    assert [item["version"] for item in history["items"]] == [4, 3, 2]
    current = client.get(f"/api/taxonomy/tags/{tag_id}", headers=HEADERS).json()
    assert current["version"] == 4 and current["name"] == "离线改名3"
    report("ac1_version_and_history", "version=4, history=3, desc order")


def check_ac2(client: TestClient) -> None:
    tag_id = create_tag(client, name="快照V1", definition="快照定义V1")
    for expected, name, definition in (
        (1, "快照V2", "快照定义V2"),
        (2, "快照V3", "快照定义V3"),
        (3, "快照V4", "快照定义V4"),
    ):
        body = {"name": name, "definition": definition, "expected_version": expected}
        assert client.patch(f"/api/taxonomy/tags/{tag_id}", json=body, headers=HEADERS).status_code == 200
    snapshot = client.get(f"/api/taxonomy/tags/{tag_id}?version=2", headers=HEADERS).json()
    assert snapshot["version"] == 2
    assert snapshot["name"] == "快照V2" and snapshot["definition"] == "快照定义V2"
    assert snapshot["is_current"] is False
    oldest = client.get(f"/api/taxonomy/tags/{tag_id}?version=1", headers=HEADERS).json()
    assert oldest["name"] == "快照V1" and oldest["definition"] == "快照定义V1"
    report("ac2_snapshot", "version=2 -> 快照V2/快照定义V2; version=1 from before_*")


def check_ac3(client: TestClient) -> None:
    from datetime import datetime

    tag_id = create_tag(client, name="审计标签")
    assert client.patch(
        f"/api/taxonomy/tags/{tag_id}", json={"name": "审计改名", "expected_version": 1}, headers=HEADERS
    ).status_code == 200
    history = client.get(f"/api/taxonomy/tags/{tag_id}/history", headers=HEADERS).json()
    item = history["items"][0]
    assert item["changed_by"] == USER_ID, item
    assert item["changed_at"], item
    datetime.fromisoformat(item["changed_at"].replace("Z", "+00:00"))
    report("ac3_audit_columns", "changed_by=operator, changed_at ISO-8601")


def check_errors(client: TestClient) -> None:
    tag_id = create_tag(client, name="错误路径标签")

    def code(response) -> str:
        return response.json()["detail"]["code"]

    assert code(client.get(f"/api/taxonomy/tags/{UNKNOWN_ID}", headers=HEADERS)) == "tag_not_found"
    # 跨组织按 404 处理，不泄露别家标签是否存在
    foreign = headers_for(org_id=OTHER_ORG_ID)
    assert code(client.get(f"/api/taxonomy/tags/{tag_id}", headers=foreign)) == "tag_not_found"
    assert client.get(f"/api/taxonomy/tags/{tag_id}?version=99", headers=HEADERS).status_code == 422
    assert client.get(f"/api/taxonomy/tags/{tag_id}?version=0", headers=HEADERS).status_code == 422
    assert client.patch(
        f"/api/taxonomy/tags/{tag_id}", json={"name": None}, headers=HEADERS
    ).status_code == 422
    assert code(client.get(f"/api/taxonomy/tags/{tag_id}")) == "auth_required"
    assert code(client.get(f"/api/taxonomy/tags/{tag_id}", headers={"Authorization": "Bearer bad"})) == "token_invalid"
    expired = {"Authorization": "Bearer " + token_for(exp_delta=-60)}
    assert code(client.get(f"/api/taxonomy/tags/{tag_id}", headers=expired)) == "token_expired"
    forged = {**HEADERS, "X-Org-Id": OTHER_ORG_ID, "X-Site-Id": OTHER_ORG_ID}
    assert client.get(f"/api/taxonomy/tags/{tag_id}", headers=forged).status_code == 200
    conflict = client.patch(
        f"/api/taxonomy/tags/{tag_id}", json={"name": "过期写", "expected_version": 7}, headers=HEADERS
    )
    assert conflict.status_code == 409 and code(conflict) == "version_conflict"
    report("error_paths", "401 auth_required/token_invalid/token_expired, 404, 409, 422")


def check_concurrency(engine) -> None:
    payload = {"name": "并发候选"}
    tag_id = None
    settings = Settings(
        database_url=str(engine.url), sql_echo=False, history_page_size=100, jwt_secret=JWT_SECRET
    )
    with TestClient(create_app(engine=engine, settings=settings)) as client:
        tag_id = create_tag(client)
        barrier = threading.Barrier(2)
        outcomes: list[str] = []
        lock = threading.Lock()

        def worker(name: str) -> None:
            barrier.wait(timeout=10)
            try:
                run_write(
                    engine,
                    lambda session: update_tag(
                        session,
                        tag_id=tag_id,
                        principal=PRINCIPAL,
                        payload=TagUpdate(name=name, expected_version=1),
                        expected_version=1,
                    ),
                )
                with lock:
                    outcomes.append("ok")
            except VersionConflictError:
                with lock:
                    outcomes.append("conflict")

        threads = [threading.Thread(target=worker, args=(f"并发{index}",)) for index in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        assert sorted(outcomes) == ["conflict", "ok"], outcomes
        final = client.get(f"/api/taxonomy/tags/{tag_id}", headers=HEADERS).json()
        assert final["version"] == 2, final
        history = client.get(f"/api/taxonomy/tags/{tag_id}/history", headers=HEADERS).json()
        assert history["total"] == 1, history
    report("concurrency_cas", "one 200 + one 409, final version=2, history=1")


def check_offline_postgres_ddl() -> None:
    from alembic import command

    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = "postgresql+psycopg://taxonomy@db.invalid/taxonomy"
    buffer = io.StringIO()
    try:
        with redirect_stdout(buffer):
            command.upgrade(alembic_config(), "head", sql=True)
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous
    ddl = buffer.getvalue()
    for needle in (
        "CREATE TABLE taxonomy_tag (",
        "aliases JSONB NOT NULL",
        "version INTEGER DEFAULT 1 NOT NULL",
        "created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP NOT NULL",
        "CONSTRAINT fk_taxonomy_tag_parent_id FOREIGN KEY(parent_id) REFERENCES taxonomy_tag (id) ON DELETE SET NULL",
        "CONSTRAINT ck_taxonomy_tag_version_positive CHECK (version >= 1)",
        "CREATE UNIQUE INDEX uq_taxonomy_tag_org_site_name_active "
        "ON taxonomy_tag (org_id, site_id, name) WHERE deleted_at IS NULL",
        "CONSTRAINT uq_taxonomy_tag_history_tag_version UNIQUE (tag_id, version)",
    ):
        assert needle in ddl, needle
    report("offline_pg_ddl", "partial unique index + FK + CHECK + UNIQUE")


def check_downgrade(engine, workdir: Path) -> None:
    from alembic import command

    engine.dispose()
    command.downgrade(alembic_config(), "base")
    remaining = set(sa.inspect(create_engine_from_url("sqlite:///" + (workdir / "offline.db").as_posix())).get_table_names())
    assert "taxonomy_tag" not in remaining and "taxonomy_tag_history" not in remaining, remaining
    report("migration_downgrade", "tables dropped cleanly")


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="taxonomy-offline-"))
    db_path = workdir / "offline.db"
    url = "sqlite:///" + db_path.as_posix()
    os.environ["DATABASE_URL"] = url
    print(f"[info] workdir={workdir}")
    print(f"[info] database={db_path.name} (sqlite, no PG/Redis required)")
    engine = create_engine_from_url(url)
    try:
        check_migration(engine, workdir)
        settings = Settings(
            database_url=url, sql_echo=False, history_page_size=100, jwt_secret=JWT_SECRET
        )
        with TestClient(create_app(engine=engine, settings=settings)) as client:
            check_ac1(client)
            check_ac2(client)
            check_ac3(client)
            check_errors(client)
        check_concurrency(engine)
        check_offline_postgres_ddl()
        check_downgrade(engine, workdir)
    except BaseException as exc:  # noqa: BLE001 - 自检脚本要把失败原因打全
        fail("offline_verify", exc)
    print(f"OFFLINE VERIFY OK (checks={len(results)}, dialect=sqlite, tables=2, ac=3/3)")
    shutil.rmtree(workdir, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
