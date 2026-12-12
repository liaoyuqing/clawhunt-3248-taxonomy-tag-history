"""错误路径：401 / 403 / 404 / 409 / 422。"""
from __future__ import annotations

from conftest import (
    ORG_ID,
    OTHER_ORG_ID,
    SITE_ID,
    USER_ID,
    create_tag,
    error_code,
    headers,
    patch_tag,
)

UNKNOWN_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def test_error_404_for_unknown_or_malformed_ids(client):
    assert error_code(client.get(f"/api/taxonomy/tags/{UNKNOWN_ID}/history", headers=headers())) == "tag_not_found"
    assert error_code(client.get(f"/api/taxonomy/tags/{UNKNOWN_ID}", headers=headers())) == "tag_not_found"
    assert error_code(client.get(f"/api/taxonomy/tags/{UNKNOWN_ID}?version=1", headers=headers())) == "tag_not_found"
    assert error_code(client.get("/api/taxonomy/tags/not-a-uuid", headers=headers())) == "tag_not_found"
    assert error_code(client.get("/api/taxonomy/tags/not-a-uuid/history", headers=headers())) == "tag_not_found"
    assert client.patch(
        f"/api/taxonomy/tags/{UNKNOWN_ID}", json={"name": "x"}, headers=headers()
    ).status_code == 404
    assert client.delete(f"/api/taxonomy/tags/{UNKNOWN_ID}", headers=headers()).status_code == 404


def test_error_404_when_tag_belongs_to_another_org(client):
    """跨组织访问与不存在同样返回 404，不泄露别家标签是否存在。"""
    tag_id = create_tag(client)
    foreign = headers(org_id=OTHER_ORG_ID)
    assert error_code(client.get(f"/api/taxonomy/tags/{tag_id}", headers=foreign)) == "tag_not_found"
    assert error_code(client.get(f"/api/taxonomy/tags/{tag_id}/history", headers=foreign)) == "tag_not_found"
    assert error_code(
        client.patch(f"/api/taxonomy/tags/{tag_id}", json={"name": "越权改名"}, headers=foreign)
    ) == "tag_not_found"
    assert error_code(client.delete(f"/api/taxonomy/tags/{tag_id}", headers=foreign)) == "tag_not_found"


def test_error_404_after_soft_delete(client):
    tag_id = create_tag(client)
    assert client.get(f"/api/taxonomy/tags/{tag_id}", headers=headers()).status_code == 200
    deleted = client.delete(f"/api/taxonomy/tags/{tag_id}", headers=headers())
    assert deleted.status_code == 200
    assert deleted.json()["deleted_at"]
    assert error_code(client.get(f"/api/taxonomy/tags/{tag_id}", headers=headers())) == "tag_not_found"
    assert error_code(client.get(f"/api/taxonomy/tags/{tag_id}/history", headers=headers())) == "tag_not_found"


def test_error_422_for_invalid_version(client):
    tag_id = create_tag(client)
    assert client.get(f"/api/taxonomy/tags/{tag_id}?version=0", headers=headers()).status_code == 422
    assert client.get(f"/api/taxonomy/tags/{tag_id}?version=-3", headers=headers()).status_code == 422
    assert client.get(f"/api/taxonomy/tags/{tag_id}?version=abc", headers=headers()).status_code == 422
    over = client.get(f"/api/taxonomy/tags/{tag_id}?version=99", headers=headers())
    assert over.status_code == 422
    assert error_code(over) == "invalid_version"


def test_error_422_for_invalid_payloads(client):
    tag_id = create_tag(client)
    bad = [
        {"name": "   "},
        {"name": "x" * 121},
        {"name": "ok", "unknown_field": 1},
        {"name": "ok", "aliases": ["a" * 81]},
        {"name": "ok", "parent_id": "not-a-uuid"},
    ]
    for payload in bad:
        assert client.post("/api/taxonomy/tags", json=payload, headers=headers()).status_code == 422, payload

    assert client.patch(
        f"/api/taxonomy/tags/{tag_id}", json={"name": None}, headers=headers()
    ).status_code == 422
    assert client.patch(
        f"/api/taxonomy/tags/{tag_id}", json={"definition": None}, headers=headers()
    ).status_code == 422
    assert client.patch(
        f"/api/taxonomy/tags/{tag_id}", json={"expected_version": 0}, headers=headers()
    ).status_code == 422
    assert client.patch(
        f"/api/taxonomy/tags/{tag_id}", json={"nope": True}, headers=headers()
    ).status_code == 422


def test_error_422_for_invalid_parent(client):
    tag_id = create_tag(client)
    self_parent = patch_tag(client, tag_id, expected_version=1, parent_id=tag_id)
    assert self_parent.status_code == 422
    assert error_code(self_parent) == "invalid_parent"
    missing_parent = patch_tag(client, tag_id, expected_version=1, parent_id=UNKNOWN_ID)
    assert missing_parent.status_code == 422
    assert error_code(missing_parent) == "invalid_parent"


def test_error_409_for_duplicate_name(client):
    create_tag(client, name="重名标签")
    duplicate = client.post("/api/taxonomy/tags", json={"name": "重名标签"}, headers=headers())
    assert duplicate.status_code == 409
    assert error_code(duplicate) == "name_conflict"

    other = create_tag(client, name="另一个标签", definition="另一个")
    renamed = patch_tag(client, other, expected_version=1, name="重名标签")
    assert renamed.status_code == 409
    assert error_code(renamed) == "name_conflict"


def test_error_409_when_deleting_parent_with_children(client):
    parent = create_tag(client, name="父标签")
    child = create_tag(client, name="子标签", parent_id=parent)
    assert client.delete(f"/api/taxonomy/tags/{parent}", headers=headers()).status_code == 409
    assert client.get(f"/api/taxonomy/tags/{child}", headers=headers()).status_code == 200


def test_error_401_for_missing_or_malformed_authorization(client):
    tag_id = create_tag(client)
    no_token = client.get(f"/api/taxonomy/tags/{tag_id}")
    assert no_token.status_code == 401
    assert error_code(no_token) == "auth_required"
    # 只有身份请求头、没有令牌：必须 401，不能回退到请求头身份。
    header_only = client.get(f"/api/taxonomy/tags/{tag_id}", headers={"X-Org-Id": ORG_ID, "X-Site-Id": SITE_ID})
    assert header_only.status_code == 401
    assert error_code(header_only) == "auth_required"
    for value in ["Token abc", "Bearer", "Bearer not-a-jwt", "Basic abc"]:
        bad = client.get(f"/api/taxonomy/tags/{tag_id}", headers={"Authorization": value})
        assert bad.status_code == 401, value
        assert error_code(bad) == "token_invalid", value


def test_if_match_header_paths(client):
    tag_id = create_tag(client)
    mismatch = client.patch(
        f"/api/taxonomy/tags/{tag_id}",
        json={"name": "改一下", "expected_version": 1},
        headers={**headers(), "If-Match": '"2"'},
    )
    assert mismatch.status_code == 422
    assert error_code(mismatch) == "invalid_version"

    garbage = client.patch(
        f"/api/taxonomy/tags/{tag_id}",
        json={"name": "改一下"},
        headers={**headers(), "If-Match": "abc"},
    )
    assert garbage.status_code == 422
    assert error_code(garbage) == "invalid_version"

    ok = client.patch(
        f"/api/taxonomy/tags/{tag_id}",
        json={"name": "改一下"},
        headers={**headers(), "If-Match": 'W/"1"'},
    )
    assert ok.status_code == 200
    assert ok.json()["version"] == 2


def test_noop_patch_does_not_bump_version(client):
    tag_id = create_tag(client, name="不变标签", definition="不变定义")
    same = patch_tag(client, tag_id, expected_version=1, name="不变标签", definition="不变定义")
    assert same.status_code == 200
    assert same.json()["version"] == 1
    assert same.json()["changed_fields"] == []
    assert client.get(f"/api/taxonomy/tags/{tag_id}/history", headers=headers()).json()["total"] == 0


def test_site_scope_is_separate_but_names_are_not_global(client):
    from conftest import OTHER_SITE_ID

    create_tag(client, name="站点私有标签")
    other_site = client.post(
        "/api/taxonomy/tags",
        json={"name": "站点私有标签"},
        headers=headers(site_id=OTHER_SITE_ID),
    )
    assert other_site.status_code == 201
