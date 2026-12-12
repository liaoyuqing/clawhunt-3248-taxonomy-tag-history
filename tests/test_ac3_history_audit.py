"""验收标准 3：历史记录包含操作人与时间。"""
from __future__ import annotations

from datetime import datetime

from conftest import OTHER_USER_ID, USER_ID, create_tag, headers, patch_tag


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def test_ac3_history_rows_carry_operator_and_timestamp(client):
    tag_id = create_tag(client)
    assert patch_tag(client, tag_id, expected_version=1, name="第一次改名").status_code == 200
    second = client.patch(
        f"/api/taxonomy/tags/{tag_id}",
        json={"name": "第二次改名", "expected_version": 2},
        headers=headers(user_id=OTHER_USER_ID),
    )
    assert second.status_code == 200, second.text

    payload = client.get(f"/api/taxonomy/tags/{tag_id}/history", headers=headers()).json()
    assert payload["total"] == 2
    newest, oldest = payload["items"][0], payload["items"][1]

    assert newest["changed_by"] == OTHER_USER_ID
    assert oldest["changed_by"] == USER_ID
    assert newest["changed_by"] != oldest["changed_by"]

    assert newest["changed_at"] and oldest["changed_at"]
    assert _parse(newest["changed_at"]) >= _parse(oldest["changed_at"])
    assert newest["version"] == 3 and oldest["version"] == 2


def test_ac3_current_view_exposes_last_operator(client):
    tag_id = create_tag(client)
    patch_tag(client, tag_id, expected_version=1, definition="由默认操作人修改")
    current = client.get(f"/api/taxonomy/tags/{tag_id}", headers=headers()).json()
    assert current["changed_by"] == USER_ID
    assert current["changed_at"] is not None
    assert current["created_by"] == USER_ID
