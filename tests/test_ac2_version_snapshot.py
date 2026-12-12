"""验收标准 2：GET ?version=n 返回第 n 个版本的名称与定义。"""
from __future__ import annotations

from conftest import create_tag, headers, patch_tag


def test_ac2_version_2_snapshot_returns_second_version_name_and_definition(client):
    tag_id = create_tag(client, name="标签V1", definition="定义V1")

    for expected, (name, definition) in enumerate(
        [("标签V2", "定义V2"), ("标签V3", "定义V3"), ("标签V4", "定义V4")], start=1
    ):
        response = patch_tag(client, tag_id, expected_version=expected, name=name, definition=definition)
        assert response.status_code == 200, response.text

    snapshot = client.get(f"/api/taxonomy/tags/{tag_id}?version=2", headers=headers())
    assert snapshot.status_code == 200
    body = snapshot.json()
    assert body["version"] == 2
    assert body["name"] == "标签V2"
    assert body["definition"] == "定义V2"
    assert body["is_current"] is False

    current = client.get(f"/api/taxonomy/tags/{tag_id}", headers=headers()).json()
    assert current["version"] == 4
    assert current["name"] == "标签V4"
    assert current["is_current"] is True


def test_ac2_version_1_snapshot_comes_from_before_columns(client):
    tag_id = create_tag(client, name="初始名", definition="初始定义", aliases=["原始别名"])
    patch_tag(client, tag_id, expected_version=1, name="改名了", definition="改定义了", aliases=[])

    snapshot = client.get(f"/api/taxonomy/tags/{tag_id}?version=1", headers=headers())
    assert snapshot.status_code == 200
    body = snapshot.json()
    assert body["version"] == 1
    assert body["name"] == "初始名"
    assert body["definition"] == "初始定义"
    assert body["aliases"] == ["原始别名"]
    assert body["is_current"] is False


def test_ac2_every_intermediate_version_is_resolvable(client):
    tag_id = create_tag(client, name="N1", definition="D1")
    for expected, name in enumerate(["N2", "N3", "N4", "N5"], start=1):
        assert patch_tag(client, tag_id, expected_version=expected, name=name).status_code == 200

    seen = {}
    for version in range(1, 6):
        response = client.get(f"/api/taxonomy/tags/{tag_id}?version={version}", headers=headers())
        assert response.status_code == 200, response.text
        seen[version] = (response.json()["name"], response.json()["definition"])
    assert seen[1] == ("N1", "D1")
    assert seen[2] == ("N2", "D1")
    assert seen[5] == ("N5", "D1")
