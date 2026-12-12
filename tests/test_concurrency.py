"""并发两写：版本 CAS 乐观锁，第二个写入者拿 409 且不丢版本。"""
from __future__ import annotations

import threading

from conftest import ORG_ID, SITE_ID, USER_ID, create_tag, headers

from app.db import run_write
from app.deps import Principal
from app.errors import VersionConflictError
from app.schemas import TagUpdate
from app.service import update_tag


PRINCIPAL = Principal(org_id=ORG_ID, site_id=SITE_ID, user_id=USER_ID)


def _attempt_update(engine, tag_id: str, name: str, expected_version: int | None):
    payload = TagUpdate(name=name, expected_version=expected_version)
    try:
        outcome = run_write(
            engine,
            lambda session: update_tag(
                session,
                tag_id=tag_id,
                principal=PRINCIPAL,
                payload=payload,
                expected_version=expected_version,
            ),
        )
        return ("ok", outcome.view.version)
    except VersionConflictError as exc:
        return ("conflict", str(exc))


def _race(engine, tag_id: str, names: list[str], expected_version=None):
    """让所有写者用同一个 expected_version 同时起跑，返回 {name: (kind, detail)}。"""
    barrier = threading.Barrier(len(names))
    results: dict[str, tuple[str, object]] = {}
    lock = threading.Lock()

    def worker(name: str) -> None:
        barrier.wait(timeout=10)
        result = _attempt_update(engine, tag_id, name, expected_version)
        with lock:
            results[name] = result

    threads = [threading.Thread(target=worker, args=(name,)) for name in names]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    return results


def test_two_concurrent_writers_same_expected_version_one_wins(client, sqlite_engine):
    tag_id = create_tag(client)
    results = _race(sqlite_engine, tag_id, ["并发A", "并发B"], expected_version=1)

    kinds = sorted(kind for kind, _ in results.values())
    assert kinds == ["conflict", "ok"], results

    current = client.get(f"/api/taxonomy/tags/{tag_id}", headers=headers()).json()
    assert current["version"] == 2
    assert current["name"] in {"并发A", "并发B"}
    history = client.get(f"/api/taxonomy/tags/{tag_id}/history", headers=headers()).json()
    assert history["total"] == 1
    assert [item["version"] for item in history["items"]] == [2]


def test_conflicted_writer_can_retry_with_fresh_version(client, sqlite_engine):
    tag_id = create_tag(client)
    results = _race(sqlite_engine, tag_id, ["先到", "后到"], expected_version=1)
    winner = next(name for name, (kind, _) in results.items() if kind == "ok")
    loser = next(name for name, (kind, _) in results.items() if kind == "conflict")
    assert winner != loser

    retry = _attempt_update(sqlite_engine, tag_id, "重试成功", expected_version=2)
    assert retry == ("ok", 3)

    current = client.get(f"/api/taxonomy/tags/{tag_id}", headers=headers()).json()
    assert current["version"] == 3
    history = client.get(f"/api/taxonomy/tags/{tag_id}/history", headers=headers()).json()
    assert history["total"] == 2
    assert {item["version"] for item in history["items"]} == {2, 3}
    assert history["items"][0]["version"] == 3


def test_stale_version_is_rejected_without_touching_history(client, sqlite_engine):
    tag_id = create_tag(client)
    assert _attempt_update(sqlite_engine, tag_id, "第一改", expected_version=1) == ("ok", 2)
    stale = _attempt_update(sqlite_engine, tag_id, "过期改", expected_version=1)
    assert stale[0] == "conflict"
    history = client.get(f"/api/taxonomy/tags/{tag_id}/history", headers=headers()).json()
    assert history["total"] == 1
    assert history["items"][0]["name"] == "第一改"
