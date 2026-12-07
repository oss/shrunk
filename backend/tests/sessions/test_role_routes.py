"""Role operations checked over HTTP against the public contract."""

import base64
from datetime import datetime
from bson import ObjectId
import pytest
from tests.wire import BACKEND, isolated
from tests.wire import servers
from tests.sessions.test_identity_routes_http import send, authenticate


@pytest.fixture(scope="module")
def role_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("role-servers"),
    ) as pair:
        yield pair


@pytest.fixture
def subjects(role_servers):
    with isolated(role_servers) as pair:
        yield pair


def entity_path(role="blocked_url", entity="https://example.com/path"):
    return f"/api/core/role/{role}/entity/" + base64.b32encode(entity.encode()).decode()


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_role_text_permissions(subjects, actor):
    authenticate(subjects, actor)
    status = 401 if actor is None else 200 if actor == "admin" else 403
    response = send(subjects, "GET", "/api/core/role/blocked_url/text", status)[0]
    if status == 200:
        assert response.json()["text"]["title"] == "Blocked URLs"
        assert response.json()["text"]["grant_button"] == "BLOCK"
        assert response.json()["text"]["allow_comment"] is False


def test_role_text_legacy_roles_and_methods(subjects):
    authenticate(subjects, "admin")
    send(subjects, "GET", "/api/core/role/unknown/text", 500)
    send(subjects, "GET", "/api/core/role/whitelisted/text", 403)
    send(subjects, "OPTIONS", "/api/core/role/blocked_url/text", 200)
    send(subjects, "HEAD", "/api/core/role/blocked_url/text", 200)
    send(subjects, "POST", "/api/core/role/blocked_url/text", 405)
    send(subjects, "GET", "/api/core/role/blocked_url/text/", 404)
    authenticate(subjects, "facstaff")
    send(subjects, "GET", "/api/core/role/whitelisted/text", 500)


def seed_grants(subjects):
    _client, db = subjects
    db.grants.insert_many(
        [
            {
                "role": "blocked_url",
                "entity": "example.com",
                "granted_by": "manual",
                "comment": "keep",
                "time_granted": datetime(2026, 1, 1),
            },
            {"role": "blocked_url", "entity": "old.example.com", "granted_by": "manual"},
            {"role": "whitelisted", "entity": "one", "granted_by": "DEV_FACSTAFF"},
            {"role": "whitelisted", "entity": "two", "granted_by": "DEV_ADMIN"},
        ]
    )


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_role_entities_permissions(subjects, actor):
    seed_grants(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 200 if actor == "admin" else 403
    response = send(subjects, "GET", "/api/core/role/blocked_url/entity", status)[0]
    if status == 200:
        assert response.json() == {
            "entities": [
                {
                    "entity": "example.com",
                    "granted_by": "manual",
                    "comment": "keep",
                    "time_granted": "2026-01-01T00:00:00+00:00",
                },
                {"entity": "old.example.com", "granted_by": "manual", "comment": None, "time_granted": None},
            ]
        }


def test_role_entities_whitelist_and_methods(subjects):
    seed_grants(subjects)
    authenticate(subjects, "admin")
    send(subjects, "GET", "/api/core/role/whitelisted/entity", 403)
    send(subjects, "GET", "/api/core/role/unknown/entity", 200, {"entities": []})
    send(subjects, "HEAD", "/api/core/role/blocked_url/entity", 200)
    send(subjects, "OPTIONS", "/api/core/role/blocked_url/entity", 200)
    send(subjects, "POST", "/api/core/role/blocked_url/entity", 405)
    authenticate(subjects, "facstaff")
    response = send(subjects, "GET", "/api/core/role/whitelisted/entity", 200)[0]
    assert [row["entity"] for row in response.json()["entities"]] == ["one"]
    _client, db = subjects
    db.users.update_one({"netid": "DEV_FACSTAFF"}, {"$push": {"roles": {"role": "admin"}}})
    response = send(subjects, "GET", "/api/core/role/whitelisted/entity", 200)[0]
    assert [row["entity"] for row in response.json()["entities"]] == ["one", "two"]


def test_role_entities_stream_multiple_batches_with_grantor_scope(subjects):
    _client, db = subjects
    db.grants.insert_many(
        {"role": "whitelisted", "entity": f"DEV_BATCH_{i}", "granted_by": "DEV_FACSTAFF", "private": "omit"}
        for i in range(250)
    )
    db.grants.insert_one({"role": "whitelisted", "entity": "OTHER", "granted_by": "DEV_ADMIN"})
    authenticate(subjects, "facstaff")
    rows = send(subjects, "GET", "/api/core/role/whitelisted/entity", 200)[0].json()["entities"]
    assert {row["entity"] for row in rows} == {f"DEV_BATCH_{i}" for i in range(250)}
    assert all("private" not in row for row in rows)


def test_block_and_unblock_process_multiple_batches_and_keep_overlapping_blocks(subjects):
    _client, db = subjects
    db.urls.insert_many(
        {"long_url": f"https://{'sub.' if i % 2 else ''}example.com/{i}", "deleted": False} for i in range(600)
    )
    db.urls.insert_one({"long_url": "https://example.com/manual", "deleted": True, "deleted_by": "manual"})
    authenticate(subjects, "admin")
    send(subjects, "PUT", entity_path(), 204, json={})
    assert db.urls.count_documents({"deleted_by": "!BLOCKED"}) == 600
    db.grants.insert_one({"role": "blocked_url", "entity": "sub.example.com", "granted_by": "DEV_ADMIN"})
    send(subjects, "DELETE", entity_path(entity="example.com"), 204)
    assert db.urls.count_documents({"deleted_by": "!BLOCKED"}) == 300
    assert db.urls.count_documents({"deleted": False}) == 300
    assert db.urls.count_documents({"deleted_by": "manual"}) == 1


@pytest.mark.parametrize("action", ["block", "unblock"])
def test_blocklist_batch_failure_can_be_retried(subjects, action):
    _client, db = subjects
    blocked = action == "unblock"
    db.urls.insert_many(
        {
            "_id": ObjectId(f"{i + 1:024x}"),
            "long_url": f"https://example.com/{i}",
            "deleted": blocked,
            **({"deleted_by": "!BLOCKED"} if blocked else {}),
        }
        for i in range(501)
    )
    if blocked:
        db.grants.insert_one({"role": "blocked_url", "entity": "example.com", "granted_by": "DEV_ADMIN"})
    authenticate(subjects, "admin")
    failing_id = ObjectId(f"{301:024x}")
    db.command("collMod", "urls", validator={"$or": [{"_id": {"$ne": failing_id}}, {"deleted": blocked}]})
    try:
        if blocked:
            send(subjects, "DELETE", entity_path(entity="example.com"), 500)
        else:
            send(subjects, "PUT", entity_path(), 500, json={})
        changed = db.urls.count_documents({"deleted": not blocked})
        assert 250 <= changed < 501
        assert db.grants.count_documents({"role": "blocked_url", "entity": "example.com"}) == 1
    finally:
        db.command("collMod", "urls", validator={})
    if blocked:
        send(subjects, "DELETE", entity_path(entity="example.com"), 204)
    else:
        send(subjects, "PUT", entity_path(), 204, json={})
    assert db.urls.count_documents({"deleted": not blocked}) == 501
    assert db.grants.count_documents({"role": "blocked_url", "entity": "example.com"}) == (0 if blocked else 1)


def validation_path(role, entity):
    return f"/api/core/role/{role}/validate_entity/" + base64.b32encode(entity.encode()).decode()


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_role_validation_permissions(subjects, actor):
    authenticate(subjects, actor)
    status = 401 if actor is None else 200 if actor == "admin" else 403
    send(
        subjects,
        "GET",
        validation_path("blocked_url", "https://example.com"),
        status,
        {"valid": True} if status == 200 else None,
    )
    status = 401 if actor is None else 200 if actor in ["admin", "facstaff"] else 403
    send(
        subjects, "GET", validation_path("whitelisted", "anything"), status, {"valid": True} if status == 200 else None
    )


@pytest.mark.parametrize(
    ("role", "entity", "valid"),
    [
        ("blocked_url", "https://example.com/path", True),
        ("blocked_url", "example.com", False),
        ("blocked_url", "bad", False),
        ("unknown", "anything", True),
    ],
)
def test_role_validation_entities(subjects, role, entity, valid):
    authenticate(subjects, "admin")
    expected = {"valid": valid}
    if not valid:
        expected["reason"] = "That entity is not valid for this role."
    send(subjects, "GET", validation_path(role, entity), 200, expected)
    send(subjects, "HEAD", validation_path(role, entity), 200)
    send(subjects, "OPTIONS", validation_path(role, entity), 200)
    send(subjects, "POST", validation_path(role, entity), 405)


def test_role_validation_encoding(subjects):
    for method in ["GET", "OPTIONS", "POST"]:
        send(subjects, method, "/api/core/role/blocked_url/validate_entity/74======", 405 if method == "POST" else 404)


def seed_domain_links(subjects):
    _client, db = subjects
    db.urls.insert_many(
        [
            {"_id": ObjectId("665200000000000000000101"), "long_url": "https://example.com/path", "deleted": False},
            {
                "_id": ObjectId("665200000000000000000102"),
                "long_url": "https://sub.example.com/pixel",
                "is_tracking_pixel_link": True,
                "deleted": False,
            },
            {
                "_id": ObjectId("665200000000000000000103"),
                "long_url": "https://example.com/manual",
                "deleted": True,
                "deleted_by": "manual",
            },
            {
                "_id": ObjectId("665200000000000000000104"),
                "long_url": "https://notexample.com/path",
                "deleted": False,
            },
        ]
    )


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_role_grant_permissions(subjects, actor):
    seed_domain_links(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 204 if actor == "admin" else 403
    send(subjects, "PUT", entity_path(), status, json={"comment": "ignored menu flag still accepts"})
    _client, db = subjects
    assert db.grants.count_documents({"role": "blocked_url"}) == (1 if status == 204 else 0)
    assert db.urls.count_documents({"deleted_by": "!BLOCKED"}) == (2 if status == 204 else 0)


def test_role_grant_idempotence_and_effects(subjects):
    seed_domain_links(subjects)
    authenticate(subjects, "admin")
    send(subjects, "PUT", entity_path(), 204, json={"comment": "keep"})
    snapshots = [subjects[1].grants.find_one({"role": "blocked_url"})]
    for row in snapshots:
        assert row["entity"] == "example.com"
        assert row["granted_by"] == "DEV_ADMIN"
        assert row["comment"] == "keep"
        assert isinstance(row["time_granted"], datetime)
    send(
        subjects,
        "PUT",
        entity_path(entity="https://sub.example.com/another"),
        204,
        json={"comment": "do not overwrite"},
    )
    (_client, db), snapshot = (subjects, snapshots[0])
    assert db.grants.find_one({"role": "blocked_url"}) == snapshot
    assert db.urls.find_one({"long_url": "https://example.com/manual"})["deleted_by"] == "manual"
    assert db.urls.find_one({"long_url": "https://notexample.com/path"})["deleted"] is False
    send(subjects, "OPTIONS", entity_path(), 200)
    send(subjects, "POST", entity_path(), 405)
    send(subjects, "PUT", entity_path(entity="bad"), 400)
    send(subjects, "PUT", entity_path(role="unknown"), 500, json={})
    send(subjects, "PUT", entity_path(role="whitelisted"), 403, json={})
    authenticate(subjects, "facstaff")
    send(subjects, "PUT", entity_path(role="whitelisted"), 500, json={})


@pytest.mark.parametrize("body", [{"extra": True}, {"comment": 1}, [], None])
def test_role_grant_schema_before_auth(subjects, body):
    import json

    response = send(
        subjects, "PUT", entity_path(), 400, content=json.dumps(body), headers={"Content-Type": "application/json"}
    )[0]
    assert response.json()["error"]["code"] == ("INVALID_JSON" if body is None else "INVALID_REQUEST")
    send(subjects, "PUT", entity_path(), 400, content="{", headers={"Content-Type": "application/json"})
    send(subjects, "PUT", entity_path(), 400, content="{}", headers={"Content-Type": "text/plain"})


def test_role_grant_invalid_encoding(subjects):
    send(subjects, "PUT", "/api/core/role/blocked_url/entity/74======", 404, json={})


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_role_revoke_permissions(subjects, actor):
    seed_domain_links(subjects)
    _client, db = subjects
    db.grants.insert_one({"role": "blocked_url", "entity": "example.com", "granted_by": "manual"})
    db.urls.update_one(
        {"long_url": "https://example.com/path"},
        {"$set": {"deleted": True, "deleted_by": "!BLOCKED", "deleted_time": datetime(2026, 1, 1)}},
    )
    authenticate(subjects, actor)
    status = 401 if actor is None else 204 if actor == "admin" else 403
    send(subjects, "DELETE", entity_path(entity="example.com"), status)
    _client, db = subjects
    assert db.grants.count_documents({"role": "blocked_url", "entity": "example.com"}) == (0 if status == 204 else 1)
    assert db.urls.find_one({"long_url": "https://example.com/path"})["deleted"] is (status != 204)
    assert db.urls.find_one({"long_url": "https://example.com/manual"})["deleted_by"] == "manual"


def test_role_revoke_effects_idempotence_and_legacy(subjects):
    seed_domain_links(subjects)
    seed_grants(subjects)
    authenticate(subjects, "admin")
    _client, db = subjects
    db.grants.delete_one({"role": "blocked_url", "entity": "old.example.com"})
    db.urls.update_many(
        {
            "long_url": {
                "$in": ["https://example.com/path", "https://sub.example.com/pixel", "https://notexample.com/path"]
            }
        },
        {"$set": {"deleted": True, "deleted_by": "!BLOCKED", "deleted_time": datetime(2026, 1, 1)}},
    )
    send(subjects, "DELETE", entity_path(entity="example.com"), 204)
    _client, db = subjects
    for row in db.urls.find({"long_url": {"$in": ["https://example.com/path", "https://sub.example.com/pixel"]}}):
        assert row["deleted"] is False
        assert "deleted_by" not in row
        assert "deleted_time" not in row
    assert db.urls.find_one({"long_url": "https://notexample.com/path"})["deleted"] is True
    send(subjects, "DELETE", entity_path(entity="example.com"), 204)
    send(subjects, "DELETE", entity_path(role="unknown"), 204)
    send(subjects, "DELETE", entity_path(role="whitelisted"), 403)
    authenticate(subjects, "facstaff")
    send(subjects, "DELETE", entity_path(role="whitelisted", entity="one"), 204)
    send(subjects, "OPTIONS", entity_path(), 200)
    send(subjects, "POST", entity_path(), 405)
    send(subjects, "DELETE", "/api/core/role/blocked_url/entity/74======", 405)
