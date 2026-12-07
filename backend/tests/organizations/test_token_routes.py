"""Token foundation and management checked over real HTTP."""

from datetime import datetime
import hashlib
from argon2 import PasswordHasher
from bson import ObjectId
import pytest
from tests.wire import BACKEND, isolated
from tests.wire import servers
from tests.sessions.test_identity_routes_http import send, authenticate
from tests.organizations.test_org_routes import ORG, OTHER, MISSING, ACTORS, seed_orgs

TOKEN_ID = ObjectId("665200000000000000000401")
SECRET = "00000000-0000-4000-8000-000000000001"
LOOKUP = hashlib.sha256(SECRET.encode()).hexdigest()[:16]
TOKEN = f"{LOOKUP}.{SECRET}"


@pytest.fixture(scope="module")
def token_hash():
    return PasswordHasher().hash(SECRET)


@pytest.fixture(scope="module")
def token_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("tokens"),
    ) as pair:
        yield pair


@pytest.fixture
def subjects(token_servers):
    with isolated(token_servers) as pair:
        yield pair


def seed_token(subjects, token_hash, **changes):
    document = {
        "_id": TOKEN_ID,
        "owner": {"type": "org", "_id": ORG},
        "title": "Legacy token",
        "description": "existing token",
        "hashed_token": token_hash,
        "lookup_key": LOOKUP,
        "created_by": "original",
        "created_date": datetime(2026, 1, 1),
        "permissions": ["read:users"],
        "deleted": False,
        "deleted_by": None,
        "deleted_time": None,
    }
    document.update(changes)
    if document["owner"]["type"] == "netid" and "created_by" not in changes:
        document["created_by"] = document["owner"]["_id"]
    _client, db = subjects
    db.access_tokens.insert_one(document.copy())


@pytest.mark.parametrize(
    ("header", "code"),
    [
        (None, "MISSING_AUTHORIZATION"),
        ("", "MISSING_AUTHORIZATION"),
        ("Bearer", "INVALID_AUTHORIZATION_FORMAT"),
        ("Basic invalid", "INVALID_AUTHORIZATION_FORMAT"),
        ("bearer invalid", "INVALID_AUTHORIZATION_FORMAT"),
        ("Bearer invalid", "INVALID_TOKEN"),
        ("Bearer invalid extra", "INVALID_TOKEN"),
    ],
)
def test_token_auth_errors(subjects, header, code):
    reply = send(
        subjects, "GET", "/api/core/__test_token_auth", 401, headers={} if header is None else {"Authorization": header}
    )[0]
    assert reply.json()["error"]["code"] == code
    assert "details" in reply.json()["error"]


@pytest.mark.parametrize(
    "kind", ["valid", "netid-owner", "spacing", "wrong-secret", "revoked", "permission", "bad-hash", "unknown"]
)
def test_existing_token_auth(subjects, token_hash, kind):
    seed_orgs(subjects)
    changes = {}
    if kind == "netid-owner":
        changes["owner"] = {"type": "netid", "_id": "deleted-user"}
    if kind == "revoked":
        changes["deleted"] = True
    if kind == "permission":
        changes["permissions"] = ["read:links"]
    if kind == "bad-hash":
        changes["hashed_token"] = "broken hash"
    seed_token(subjects, token_hash, **changes)
    credential = TOKEN
    if kind == "wrong-secret":
        credential = LOOKUP + ".wrong"
    if kind == "unknown":
        credential = "unknown." + SECRET
    header = ("Bearer   " if kind == "spacing" else "Bearer ") + credential
    status = 200 if kind in ["valid", "spacing"] else 403 if kind == "permission" else 401
    reply = send(subjects, "GET", "/api/core/__test_token_auth", status, headers={"Authorization": header})[0]
    if status == 200:
        assert (
            reply.json() == {"type": "netid", "_id": "deleted-user"}
            if kind == "netid-owner"
            else reply.json() == {"type": "org", "_id": str(ORG)}
        )


def seed_token_summaries(subjects, token_hash):
    seed_token(subjects, token_hash)
    _client, db = subjects
    base = db.access_tokens.find_one({"_id": TOKEN_ID})
    for suffix, title, owner, deleted in [
        ("402", "Deleted token", {"type": "org", "_id": ORG}, True),
        ("403", "Other token", {"type": "org", "_id": OTHER}, False),
        ("404", "Super token", {"type": "netid", "_id": "DEV_ADMIN"}, False),
    ]:
        document = {
            **base,
            "_id": ObjectId("665200000000000000000" + suffix),
            "title": title,
            "owner": owner,
            "deleted": deleted,
        }
        db.access_tokens.insert_one(document)


@pytest.mark.parametrize("actor", ACTORS)
def test_org_tokens_permissions(subjects, token_hash, actor):
    seed_orgs(subjects)
    seed_token_summaries(subjects, token_hash)
    authenticate(subjects, actor)
    status = 401 if actor is None else 200 if actor in {"admin", "facstaff"} else 403
    reply = send(subjects, "GET", f"/api/core/org/{ORG}/access_token", status)[0]
    if status == 200:
        tokens = reply.json()["tokens"]
        assert [t["title"] for t in tokens] == ["Legacy token", "Deleted token"]
        assert [t["deleted"] for t in tokens] == [False, True]
        for token in tokens:
            assert token["owner"] == str(ORG)
            assert token["created_date"] == "2026-01-01T00:00:00+00:00"
            assert "hashed_token" not in token
            assert "lookup_key" not in token


def test_org_tokens_missing_empty_and_methods(subjects, token_hash):
    seed_orgs(subjects)
    authenticate(subjects, "admin")
    path = f"/api/core/org/{ORG}/access_token"
    send(subjects, "GET", path, 200, {"tokens": []})
    reply = send(subjects, "GET", f"/api/core/org/{MISSING}/access_token", 400)[0]
    assert reply.text == "No such org"
    send(subjects, "HEAD", path, 200)
    send(subjects, "OPTIONS", path, 200)
    send(subjects, "POST", path, 405)
    send(subjects, "GET", "/api/core/org/bad/access_token", 404)
    authenticate(subjects, "facstaff")
    send(subjects, "GET", f"/api/core/org/{MISSING}/access_token", 403)


@pytest.mark.parametrize("actor", ACTORS)
def test_super_tokens_permissions(subjects, token_hash, actor):
    seed_orgs(subjects)
    seed_token_summaries(subjects, token_hash)
    authenticate(subjects, actor)
    status = 401 if actor is None else 200 if actor == "admin" else 403
    reply = send(subjects, "GET", "/api/core/org/super_token", status)[0]
    if status == 200:
        assert [t["title"] for t in reply.json()["tokens"]] == ["Super token"]
        assert reply.json()["tokens"][0]["owner"] == "DEV_ADMIN"


def test_super_tokens_deleted_empty_and_methods(subjects, token_hash):
    authenticate(subjects, "admin")
    path = "/api/core/org/super_token"
    send(subjects, "GET", path, 200, {"tokens": []})
    seed_token(
        subjects,
        token_hash,
        owner={"type": "netid", "_id": "DEV_OTHER"},
        deleted=True,
        deleted_by="manual",
        deleted_time=datetime(2026, 1, 2),
    )
    row = send(subjects, "GET", path, 200)[0].json()["tokens"][0]
    assert row["deleted"] is True
    assert row["deleted_time"] == "2026-01-02T00:00:00+00:00"
    assert "hashed_token" not in row
    assert "lookup_key" not in row
    send(subjects, "HEAD", path, 200)
    send(subjects, "OPTIONS", path, 200)
    send(subjects, "POST", path, 405)


def test_token_list_streams_multiple_batches_without_secrets(subjects, token_hash):
    seed_orgs(subjects)
    seed_token(subjects, token_hash)
    _client, db = subjects
    template = db.access_tokens.find_one({"_id": TOKEN_ID})
    db.access_tokens.insert_many({**template, "_id": ObjectId(), "title": f"Token {i}"} for i in range(250))
    authenticate(subjects, "admin")
    rows = send(subjects, "GET", f"/api/core/org/{ORG}/access_token", 200)[0].json()["tokens"]
    assert len(rows) == 251
    assert {row["title"] for row in rows} == {"Legacy token", *(f"Token {i}" for i in range(250))}
    assert all("hashed_token" not in row and "lookup_key" not in row for row in rows)


def token_body(**changes):
    return {"title": "New token", "description": "migration test", "permissions": ["read:users"], **changes}


@pytest.mark.parametrize("actor", ACTORS)
@pytest.mark.parametrize("scope", ["org", "super"])
def test_token_create_permissions(subjects, actor, scope):
    seed_orgs(subjects)
    authenticate(subjects, actor)
    allowed = actor == "admin" or (scope == "org" and actor == "facstaff")
    status = 401 if actor is None else 201 if allowed else 403
    body = token_body(**({"organizationId": str(ORG)} if scope == "org" else {}))
    replies = send(
        subjects,
        "POST",
        "/api/core/org/access_token",
        status,
        dynamic_fields=("access_token",) if status == 201 else (),
        json=body,
    )
    reply, (_client, db) = (replies[0], subjects)
    assert db.access_tokens.count_documents({}) == (1 if status == 201 else 0)
    if status == 201:
        lookup, secret = reply.json()["access_token"].split(".")
        document = db.access_tokens.find_one({"lookup_key": lookup})
        assert PasswordHasher().verify(document["hashed_token"], secret)
        assert document["owner"] == (
            {"type": "org", "_id": ORG} if scope == "org" else {"type": "netid", "_id": "DEV_ADMIN"}
        )
        assert document["created_by"] == ("DEV_FACSTAFF" if actor == "facstaff" else "DEV_ADMIN")
        assert isinstance(document["created_date"], datetime)
        assert (document["expires_at"] - document["created_date"]).days == 90


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"permissions": []}, "permissions is missing"),
        ({"permissions": ["invalid"]}, "invalid permissions"),
        ({"permissions": [{}]}, "invalid permissions"),
        ({"permissions": [None]}, "invalid permissions"),
        ({"organizationId": "bad"}, "Invalid org id"),
        ({"organizationId": str(MISSING)}, "No such org"),
    ],
)
def test_token_create_invalid_values(subjects, changes, message):
    seed_orgs(subjects)
    authenticate(subjects, "admin")
    assert send(subjects, "POST", "/api/core/org/access_token", 400, json=token_body(**changes))[0].text == message
    _client, db = subjects
    assert db.access_tokens.count_documents({}) == 0


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        {},
        {"title": "x"},
        token_body(permissions="read:users"),
        token_body(organizationId=None),
        token_body(extra=True),
    ],
)
def test_token_create_schema_before_auth(subjects, body):
    import json

    send(
        subjects,
        "POST",
        "/api/core/org/access_token",
        400,
        content=json.dumps(body),
        headers={"Content-Type": "application/json"},
    )


def test_token_create_document_and_legacy_verification(subjects):
    from uuid import UUID

    authenticate(subjects, "admin")
    body = token_body(
        title="Unicode ✅",
        description="line\nsecond",
        permissions=[
            "read:users",
            "read:organizations",
            "create:organizations",
            "read:links",
            "create:links",
            "update:links",
            "read:tracking-pixels",
            "create:tracking-pixels",
            "read:users",
        ],
    )
    replies = send(subjects, "POST", "/api/core/org/access_token", 201, dynamic_fields=("access_token",), json=body)
    reply, (_client, db) = (replies[0], subjects)
    lookup, secret = reply.json()["access_token"].split(".")
    assert UUID(secret).version == 4
    assert lookup == hashlib.sha256(secret.encode()).hexdigest()[:16]
    document = db.access_tokens.find_one({"lookup_key": lookup})
    assert document["title"] == body["title"]
    assert document["description"] == body["description"]
    assert document["permissions"] == body["permissions"]
    assert document["deleted"] is False
    assert document["deleted_by"] is document["deleted_time"] is None
    credential = replies[-1].json()["access_token"]
    send(subjects, "GET", "/api/core/__test_token_auth", 200, headers={"Authorization": "Bearer " + credential})
    # Verify the candidate credential with the unchanged production public handler.
    assert subjects[0].get("/api/v1/users", headers={"Authorization": "Bearer " + credential}).status_code == 200


def test_token_create_order_and_methods(subjects):
    seed_orgs(subjects)
    authenticate(subjects, "user")
    assert (
        send(subjects, "POST", "/api/core/org/access_token", 400, json=token_body(permissions=[]))[0].text
        == "permissions is missing"
    )
    assert (
        send(subjects, "POST", "/api/core/org/access_token", 400, json=token_body(organizationId=str(MISSING)))[0].text
        == "No such org"
    )
    send(subjects, "OPTIONS", "/api/core/org/access_token", 200)
    send(subjects, "GET", "/api/core/org/access_token", 405)


@pytest.mark.parametrize("actor", ACTORS)
@pytest.mark.parametrize("scope", ["org", "super"])
def test_token_delete_permissions(subjects, token_hash, actor, scope):
    seed_orgs(subjects)
    seed_token(
        subjects,
        token_hash,
        owner={"type": "org", "_id": ORG} if scope == "org" else {"type": "netid", "_id": "DEV_USER"},
    )
    authenticate(subjects, actor)
    allowed = actor == "admin" or (scope == "org" and actor == "facstaff")
    status = 401 if actor is None else 204 if allowed else 403
    send(subjects, "DELETE", f"/api/core/org/access_token/{TOKEN_ID}", status)
    _client, db = subjects
    row = db.access_tokens.find_one({"_id": TOKEN_ID})
    assert row["deleted"] == (status == 204)
    if status == 204:
        assert row["deleted_by"] == ("DEV_FACSTAFF" if actor == "facstaff" else "DEV_ADMIN")
        assert isinstance(row["deleted_time"], datetime)


def test_token_delete_revocation_repeat_missing_and_methods(subjects, token_hash):
    seed_orgs(subjects)
    seed_token(subjects, token_hash)
    authenticate(subjects, "admin")
    headers = {"Authorization": "Bearer " + TOKEN}
    send(subjects, "GET", "/api/core/__test_token_auth", 200, headers=headers)
    path = f"/api/core/org/access_token/{TOKEN_ID}"
    send(subjects, "DELETE", path, 204)
    send(subjects, "GET", "/api/core/__test_token_auth", 401, headers=headers)
    before_repeat = [subjects[1].access_tokens.find_one({"_id": TOKEN_ID})]
    send(subjects, "DELETE", path, 204)
    assert [subjects[1].access_tokens.find_one({"_id": TOKEN_ID})] == before_repeat
    send(subjects, "DELETE", f"/api/core/org/access_token/{MISSING}", 404)
    send(subjects, "OPTIONS", path, 200)
    send(subjects, "GET", path, 405)
    send(subjects, "DELETE", "/api/core/org/access_token/bad", 404)


def test_token_delete_write_failure_preserves_token(subjects, token_hash):
    seed_orgs(subjects)
    seed_token(subjects, token_hash)
    authenticate(subjects, "admin")
    before = []
    _client, db = subjects
    before.append(db.access_tokens.find_one({"_id": TOKEN_ID}))
    db.command("collMod", "access_tokens", validator={"deleted": False})
    try:
        send(subjects, "DELETE", f"/api/core/org/access_token/{TOKEN_ID}", 500)
        (_client, db), snapshot = (subjects, before[0])
        assert db.access_tokens.find_one({"_id": TOKEN_ID}) == snapshot
        send(subjects, "GET", "/api/core/__test_token_auth", 200, headers={"Authorization": "Bearer " + TOKEN})
    finally:
        _client, db = subjects
        db.command("collMod", "access_tokens", validator={})
