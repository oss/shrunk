"""Public operations checked against the unchanged API contract."""

import pytest
from tests.wire import BACKEND, isolated
from tests.wire import servers
from tests.sessions.test_identity_routes_http import send, authenticate
from tests.organizations.test_org_routes import seed_orgs, ORG, OTHER
from tests.organizations.test_token_routes import seed_token, TOKEN, token_hash  # noqa: F401

PATH = "/api/v1/organizations"


@pytest.fixture(scope="module")
def public_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("public-servers"),
        SHRUNK_LDAP_URI="ldap://shrunk-e2e",
        SHRUNK_LDAP_QUERY_STR="uid={}",
        SHRUNK_LDAP_BASE_DN="dc=testing",
    ) as pair:
        yield pair


@pytest.fixture
def subjects(public_servers):
    with isolated(public_servers) as pair:
        yield pair


@pytest.mark.parametrize(
    ("header", "code"),
    [
        (None, "MISSING_AUTHORIZATION"),
        ("", "MISSING_AUTHORIZATION"),
        ("Bearer", "INVALID_AUTHORIZATION_FORMAT"),
        ("Basic invalid", "INVALID_AUTHORIZATION_FORMAT"),
        ("bearer invalid", "INVALID_AUTHORIZATION_FORMAT"),
        ("Bearer .", "INVALID_TOKEN"),
        ("Bearer invalid", "INVALID_TOKEN"),
        ("Bearer invalid extra", "INVALID_TOKEN"),
    ],
)
def test_public_orgs_auth_errors(subjects, header, code):
    reply = send(subjects, "GET", PATH, 401, headers={} if header is None else {"Authorization": header})[0]
    assert reply.json()["error"]["code"] == code
    assert set(reply.json()["error"]) == {"code", "message", "details"}


@pytest.mark.parametrize("kind", ["super", "org", "permission", "revoked", "bad-hash", "missing-owner-user", "spacing"])
def test_public_orgs_token_permissions(subjects, token_hash, kind):
    changes = {"permissions": ["read:organizations"], "owner": {"type": "netid", "_id": "DEV_ADMIN"}}
    if kind == "org":
        changes["owner"] = {"type": "org", "_id": ORG}
        subjects[1].organizations.insert_one({"_id": ORG, "name": "Owner", "members": [], "deleted": False})
    if kind == "permission":
        changes["permissions"] = ["read:users"]
    if kind == "revoked":
        changes["deleted"] = True
    if kind == "bad-hash":
        changes["hashed_token"] = "broken"
    if kind != "missing-owner-user":
        _client, db = subjects
        db.users.insert_one({"netid": "DEV_ADMIN", "roles": [{"role": "admin"}]})
    seed_token(subjects, token_hash, **changes)
    status = (
        403 if kind in ("org", "permission") else 401 if kind in ("revoked", "bad-hash", "missing-owner-user") else 200
    )
    reply = send(
        subjects,
        "GET",
        PATH,
        status,
        headers={"Authorization": ("Bearer   " if kind == "spacing" else "Bearer ") + TOKEN},
    )[0]
    if status == 200:
        assert reply.json() == {"organizations": []}
    elif kind == "org":
        assert reply.json() == {
            "error": {
                "code": "INSUFFICIENT_PERMISSIONS",
                "message": "You do not have permission to view all organizations",
                "details": "This operation requires a Super Token",
            }
        }


def test_public_orgs_fields_deleted_order_and_query(subjects, token_hash):
    seed_orgs(subjects)
    subjects[1].users.insert_one({"netid": "deleted-user", "roles": [{"role": "admin"}]})
    seed_token(subjects, token_hash, permissions=["read:organizations"], owner={"type": "netid", "_id": "deleted-user"})
    reply = send(subjects, "GET", PATH + "?unexpected=ignored", 200, headers={"Authorization": "Bearer " + TOKEN})[0]
    rows = reply.json()["organizations"]
    assert [row["name"] for row in rows] == ["MainOrg", "OtherOrg", "DeletedOrg"]
    assert rows[0] == {
        "orgId": str(ORG),
        "name": "MainOrg",
        "members": ["DEV_FACSTAFF", "DEV_USER", "DEV_PWR_USER", "DEV_GUEST"],
    }
    assert rows[1] == {"orgId": str(OTHER), "name": "OtherOrg", "members": ["OTHERADMIN"]}
    assert all(set(row) == {"orgId", "name", "members"} for row in rows)


def test_blacklisted_admin_cannot_use_super_token(subjects, token_hash):
    _client, db = subjects
    db.users.insert_one({"netid": "DEV_ADMIN", "roles": [{"role": "admin"}, {"role": "blacklisted"}]})
    seed_token(subjects, token_hash, permissions=["read:organizations"], owner={"type": "netid", "_id": "DEV_ADMIN"})
    headers = {"Authorization": "Bearer " + TOKEN}
    send(subjects, "GET", PATH, 401, headers=headers)
    db.users.update_one({"netid": "DEV_ADMIN"}, {"$pull": {"roles": {"role": "blacklisted"}}})
    send(subjects, "GET", PATH, 200, {"organizations": []}, headers=headers)


@pytest.mark.parametrize("creator_state", ["admin", "demoted", "blacklisted", "missing"])
def test_super_token_creator_must_remain_an_active_admin(subjects, token_hash, creator_state):
    _client, db = subjects
    db.users.insert_one({"netid": "DEV_ADMIN", "roles": [{"role": "admin"}]})
    if creator_state != "missing":
        roles = [{"role": "facstaff"}] if creator_state == "demoted" else [{"role": "admin"}]
        if creator_state == "blacklisted":
            roles.append({"role": "blacklisted"})
        db.users.insert_one({"netid": "DEV_CREATOR", "roles": roles})
    seed_token(
        subjects,
        token_hash,
        permissions=["read:organizations"],
        owner={"type": "netid", "_id": "DEV_ADMIN"},
        created_by="DEV_CREATOR",
    )
    send(subjects, "GET", PATH, 200 if creator_state == "admin" else 401, headers={"Authorization": "Bearer " + TOKEN})


def test_public_orgs_methods_and_cookie_independence(subjects, token_hash):
    authenticate(subjects, "admin")
    send(subjects, "GET", PATH, 401)
    seed_token(subjects, token_hash, permissions=["read:organizations"], owner={"type": "netid", "_id": "DEV_ADMIN"})
    send(subjects, "HEAD", PATH, 200, headers={"Authorization": "Bearer " + TOKEN})
    send(subjects, "HEAD", PATH, 401)
    send(subjects, "OPTIONS", PATH, 200)
    send(subjects, "DELETE", PATH, 405)
    send(subjects, "GET", PATH + "/", 404)


def test_public_org_listings_stream_multiple_batches(subjects, token_hash):
    _client, db = subjects
    db.users.insert_one({"netid": "DEV_ADMIN", "roles": [{"role": "admin"}]})
    db.organizations.insert_many(
        {"name": f"Org {index}", "members": [{"netid": "DEV_USER", "role": "member"}], "deleted": False}
        for index in range(250)
    )
    seed_token(subjects, token_hash, permissions=["read:organizations"], owner={"type": "netid", "_id": "DEV_ADMIN"})
    headers = {"Authorization": "Bearer " + TOKEN}
    all_rows = send(subjects, "GET", PATH, 200, headers=headers)[0].json()["organizations"]
    user_rows = send(subjects, "GET", PATH + "/DEV_USER", 200, headers=headers)[0].json()["organizations"]
    assert {row["name"] for row in all_rows} == {f"Org {index}" for index in range(250)}
    assert {row["name"] for row in user_rows} == {row["name"] for row in all_rows}
    assert all(row["role"] == "member" for row in user_rows)


USER_PATH = PATH + "/DEV_USER"


@pytest.mark.parametrize(
    ("header", "code"),
    [(None, "MISSING_AUTHORIZATION"), ("Bearer", "INVALID_AUTHORIZATION_FORMAT"), ("Bearer invalid", "INVALID_TOKEN")],
)
def test_public_user_orgs_auth(subjects, header, code):
    reply = send(subjects, "GET", USER_PATH, 401, headers={} if header is None else {"Authorization": header})[0]
    assert reply.json()["error"]["code"] == code


@pytest.mark.parametrize("kind", ["org", "permission", "revoked", "bad-hash"])
def test_public_user_orgs_token_permissions(subjects, token_hash, kind):
    changes = {"permissions": ["read:organizations"], "owner": {"type": "netid", "_id": "absent-owner"}}
    subjects[1].users.insert_one({"netid": "absent-owner", "roles": [{"role": "admin"}]})
    if kind == "org":
        changes["owner"] = {"type": "org", "_id": ORG}
        subjects[1].organizations.insert_one({"_id": ORG, "name": "Owner", "members": [], "deleted": False})
    elif kind == "permission":
        changes["permissions"] = ["read:users"]
    elif kind == "revoked":
        changes["deleted"] = True
    else:
        changes["hashed_token"] = "broken"
    seed_token(subjects, token_hash, **changes)
    reply = send(
        subjects,
        "GET",
        USER_PATH,
        403 if kind in ("org", "permission") else 401,
        headers={"Authorization": "Bearer " + TOKEN},
    )[0]
    if kind == "org":
        assert reply.json()["error"] == {
            "code": "INSUFFICIENT_PERMISSIONS",
            "message": "You do not have permission to view this users organizations",
            "details": "This operation requires a Super Token",
        }


@pytest.mark.parametrize(
    "netid",
    ["DEV_USER", "DEV_FACSTAFF", "DEV_GUEST", "DEV_EMPTY", "databaseuser", "directoryuser", "unknownuser", "dev_user"],
)
def test_public_user_orgs_memberships_and_validation(subjects, token_hash, netid):
    seed_orgs(subjects)
    _client, db = subjects
    db.users.insert_one({"netid": "databaseuser", "roles": []})
    db.users.insert_one({"netid": "absent-owner", "roles": [{"role": "admin"}]})
    db.organizations.update_one({"_id": OTHER}, {"$push": {"members": {"netid": "databaseuser", "role": "member"}}})
    seed_token(subjects, token_hash, permissions=["read:organizations"], owner={"type": "netid", "_id": "absent-owner"})
    reply = send(
        subjects,
        "GET",
        PATH + "/" + netid + "?unexpected=ignored",
        400 if netid == "unknownuser" else 200,
        headers={"Authorization": "Bearer " + TOKEN},
    )[0]
    if netid == "unknownuser":
        assert reply.json()["error"] == {
            "code": "INVALID_NETID",
            "message": "Invalid netid",
            "details": "The provided netid does not exist",
        }
    else:
        role = {"DEV_USER": "member", "DEV_FACSTAFF": "admin", "DEV_GUEST": "guest"}.get(netid)
        expected = (
            [{"orgId": str(ORG), "name": "MainOrg", "role": role}]
            if role
            else ([{"orgId": str(OTHER), "name": "OtherOrg", "role": "member"}] if netid == "databaseuser" else [])
        )
        assert reply.json() == {"organizations": expected}
    _client, db = subjects
    assert db.organizations.count_documents({}) == 4
    assert db.users.count_documents({}) == 2


def test_public_user_orgs_methods_and_cookie_independence(subjects, token_hash):
    authenticate(subjects, "admin")
    send(subjects, "GET", USER_PATH, 401)
    seed_token(subjects, token_hash, permissions=["read:organizations"], owner={"type": "netid", "_id": "DEV_ADMIN"})
    headers = {"Authorization": "Bearer " + TOKEN}
    send(subjects, "HEAD", USER_PATH, 200, headers=headers)
    send(subjects, "HEAD", USER_PATH, 401)
    send(subjects, "OPTIONS", USER_PATH, 200)
    send(subjects, "POST", USER_PATH, 405, headers=headers)
    send(subjects, "GET", USER_PATH + "/", 404, headers=headers)
