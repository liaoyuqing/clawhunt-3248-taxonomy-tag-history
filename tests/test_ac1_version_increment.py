"""验收标准 1：连续修改 3 次后 version=4，历史表 3 条。"""
from __future__ import annotations

from conftest import create_tag, headers, patch_tag


def test_ac1_three_edits_yield_version_4_and_three_history_rows(client):
    tag_id = create_tag(client, name="会员等级", definition="初始定义")

    for round_no in (1, 2, 3):
        response = patch_tag(
            client,
            tag_id,
            expected_version=round_no,
            name=f"会员等级-第{round_no}版",
            definition=f"第{round_no}版定义",
            aliases=[f"别名{round_no}"],
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["version"] == round_no + 1
        assert body["is_current"] is True
        assert body["changed_fields"] == ["name", "definition", "aliases"]

    current = client.get(f"/api/taxonomy/tags/{tag_id}", headers=headers())
    assert current.status_code == 200
    assert current.json()["version"] == 4
    assert current.json()["name"] == "会员等级-第3版"

    history = client.get(f"/api/taxonomy/tags/{tag_id}/history", headers=headers())
    assert history.status_code == 200
    payload = history.json()
    assert payload["total"] == 3
    assert payload["current_version"] == 4
    assert [item["version"] for item in payload["items"]] == [4, 3, 2]

    newest = payload["items"][0]
    assert newest["name"] == "会员等级-第3版"
    assert newest["before_name"] == "会员等级-第2版"
    assert newest["definition"] == "第3版定义"
    assert newest["before_definition"] == "第2版定义"
    assert newest["changed_fields"] == ["name", "definition", "aliases"]
    assert newest["changed_by"] == "33333333-3333-4333-8333-333333333333"


def test_ac1_single_field_edit_only_bumps_the_touched_field(client):
    tag_id = create_tag(client)
    response = patch_tag(client, tag_id, expected_version=1, definition="只改定义")
    assert response.status_code == 200
    assert response.json()["changed_fields"] == ["definition"]
    assert response.json()["version"] == 2

    history = client.get(f"/api/taxonomy/tags/{tag_id}/history", headers=headers()).json()
    assert history["total"] == 1
    assert history["items"][0]["changed_fields"] == ["definition"]
    assert history["items"][0]["name"] == history["items"][0]["before_name"]
