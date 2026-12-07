"""Verify target-branch URL security behavior over native HTTP."""

import base64

import pytest
from bson import ObjectId


def role_path(entity: str) -> str:
    encoded = base64.b32encode(entity.encode()).decode()
    return f"/api/core/role/blocked_url/entity/{encoded}"


def test_blocklist_restores_links_after_last_matching_grant(http_client, database):
    assert http_client.post("/api/core/devlogins/user").status_code == 200
    created = http_client.post(
        "/api/core/link", json={"title": "Blocklist restoration", "long_url": "https://one.example.com/path"}
    )
    assert created.status_code == 201
    link_id = created.json()["id"]

    assert http_client.post("/api/core/devlogins/admin").status_code == 200
    assert http_client.put(role_path("https://example.com/path"), json={}).status_code == 204
    database.grants.insert_one({"role": "blocked_url", "entity": "one.example.com", "granted_by": "legacy"})

    assert http_client.delete(role_path("example.com")).status_code == 204
    assert http_client.post("/api/core/devlogins/user").status_code == 200
    assert http_client.get(f"/api/core/link/{link_id}").status_code == 404
    assert (
        http_client.post(
            "/api/core/link", json={"title": "Still blocked", "long_url": "https://one.example.com/again"}
        ).status_code
        == 403
    )

    assert http_client.post("/api/core/devlogins/admin").status_code == 200
    assert http_client.delete(role_path("one.example.com")).status_code == 204
    assert http_client.post("/api/core/devlogins/user").status_code == 200
    assert http_client.get(f"/api/core/link/{link_id}").status_code == 200
    assert (
        http_client.post(
            "/api/core/link", json={"title": "Unblocked", "long_url": "https://one.example.com/again"}
        ).status_code
        == 201
    )


def test_link_edit_rejects_duplicate_alias_without_changing_link(http_client, database):
    assert http_client.post("/api/core/devlogins/admin").status_code == 200
    first = http_client.post(
        "/api/core/link",
        json={"title": "First", "long_url": "https://example.com/first", "alias": "target-first"},
    )
    assert first.status_code == 201
    first = first.json()
    second = http_client.post(
        "/api/core/link",
        json={"title": "Second", "long_url": "https://example.com/second", "alias": "target-second"},
    )
    assert second.status_code == 201

    response = http_client.patch(f"/api/core/link/{first['id']}", json={"alias": "target-second"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "ALIAS_TAKEN"
    assert database.urls.find_one({"_id": ObjectId(first["id"])})["alias"] == "target-first"
