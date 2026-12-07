"""Organization operations checked over HTTP against the public contract."""

from datetime import datetime
from bson import ObjectId
import pytest
from tests.wire import BACKEND, isolated
from tests.wire import servers
from tests.sessions.test_identity_routes_http import send, authenticate

ORG = ObjectId("665200000000000000000301")
OTHER = ObjectId("665200000000000000000302")
MISSING = ObjectId("665200000000000000000399")
ACTORS = [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"]


@pytest.fixture(scope="module")
def org_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("org-servers"),
    ) as pair:
        yield pair


@pytest.fixture
def subjects(org_servers):
    with isolated(org_servers) as pair:
        yield pair


def seed_orgs(subjects):
    _client, db = subjects
    db.organizations.insert_many(
        [
            {
                "_id": ORG,
                "name": "MainOrg",
                "timeCreated": datetime(2026, 1, 1),
                "deleted": False,
                "members": [
                    {"netid": netid, "role": role, "timeCreated": datetime(2026, 1, 1)}
                    for netid, role in [
                        ("DEV_FACSTAFF", "admin"),
                        ("DEV_USER", "member"),
                        ("DEV_PWR_USER", "member"),
                        ("DEV_GUEST", "guest"),
                    ]
                ],
                "guests": [],
                "domains": [],
            },
            {
                "_id": OTHER,
                "name": "OtherOrg",
                "timeCreated": datetime(2026, 1, 1),
                "deleted": False,
                "members": [{"netid": "OTHERADMIN", "role": "admin"}],
            },
            {
                "_id": ObjectId("665200000000000000000303"),
                "name": "DeletedOrg",
                "deleted": True,
                "members": [{"netid": "DEV_USER", "role": "member"}],
            },
            {
                "_id": ObjectId("665200000000000000000304"),
                "name": "who-hidden",
                "deleted": False,
                "members": [{"netid": "DEV_USER", "role": "member"}],
            },
        ]
    )


@pytest.mark.parametrize("actor", ACTORS)
@pytest.mark.parametrize("which", ["user", "all"])
def test_org_list_permissions(subjects, actor, which):
    seed_orgs(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 403 if actor == "blacklisted" or (which == "all" and actor != "admin") else 200
    response = send(subjects, "POST", "/api/core/org/list", status, json={"which": which})[0]
    if status == 200:
        names = [row["name"] for row in response.json()["orgs"]]
        assert names == (
            ["MainOrg", "OtherOrg", "DeletedOrg"] if which == "all" else [] if actor == "admin" else ["MainOrg"]
        )
        for row in response.json()["orgs"]:
            assert "id" in row
            assert "_id" not in row
            assert "member" not in row


def test_org_list_streams_multiple_batches(subjects):
    _client, db = subjects
    db.organizations.insert_many(
        {"name": f"BatchOrg{i}", "members": [{"netid": "DEV_USER", "role": "member"}], "deleted": False}
        for i in range(250)
    )
    authenticate(subjects, "user")
    rows = send(subjects, "POST", "/api/core/org/list", 200, json={"which": "user"})[0].json()["orgs"]
    assert {row["name"] for row in rows} == {f"BatchOrg{i}" for i in range(250)}


@pytest.mark.parametrize("body", [{}, {"which": "bad"}, {"which": "user", "extra": 1}, {"which": 1}, [], None])
def test_org_list_schema_before_auth(subjects, body):
    import json

    send(
        subjects,
        "POST",
        "/api/core/org/list",
        400,
        content=json.dumps(body),
        headers={"Content-Type": "application/json"},
    )


def test_org_list_methods(subjects):
    send(subjects, "OPTIONS", "/api/core/org/list", 200)
    send(subjects, "GET", "/api/core/org/list", 405)
    send(subjects, "POST", "/api/core/org/list/", 404, json={"which": "user"})


@pytest.mark.parametrize("actor", ACTORS)
def test_org_create_permissions(subjects, actor):
    authenticate(subjects, actor)
    status = 401 if actor is None else 200 if actor in ["facstaff", "admin"] else 403
    responses = send(
        subjects,
        "POST",
        "/api/core/org",
        status,
        json={"name": "New Org_1-."},
        dynamic_fields=("id",) if status == 200 else (),
    )
    (_client, db), response = (subjects, responses[0])
    if status == 200:
        org = db.organizations.find_one({"_id": ObjectId(response.json()["id"])})
        assert response.json()["name"] == org["name"] == "New Org_1-."
        assert org["members"][0]["netid"] == ("DEV_ADMIN" if actor == "admin" else "DEV_FACSTAFF")
        assert org["members"][0]["role"] == "admin"
        assert isinstance(org["members"][0]["timeCreated"], datetime)
        assert isinstance(org["timeCreated"], datetime)
        assert org["deleted"] is False
        assert org["guests"] == org["domains"] == []
    else:
        assert db.organizations.count_documents({}) == 0


@pytest.mark.parametrize(
    "body", [{}, {"name": ""}, {"name": "bad/name"}, {"name": 1}, {"name": "Good", "extra": 1}, [], None]
)
def test_org_create_schema_before_auth(subjects, body):
    import json

    send(subjects, "POST", "/api/core/org", 400, content=json.dumps(body), headers={"Content-Type": "application/json"})


def test_org_create_duplicate_and_methods(subjects):
    seed_orgs(subjects)
    authenticate(subjects, "facstaff")
    response = send(subjects, "POST", "/api/core/org", 409, json={"name": "MainOrg"})[0]
    assert response.json()["error"]["code"] == "ORGANIZATION_NAME_TAKEN"
    send(subjects, "OPTIONS", "/api/core/org", 200)
    send(subjects, "GET", "/api/core/org", 405)
    send(subjects, "POST", "/api/core/org/", 404, json={"name": "Good"})


def seed_org_links(subjects):
    _client, db = subjects
    db.urls.insert_many(
        [
            {
                "_id": ObjectId("665200000000000000000311"),
                "alias": "owned",
                "owner": {"type": "org", "_id": ORG},
                "deleted": False,
                "viewers": [{"type": "org", "_id": ORG}],
                "editors": [],
                "visits": 5,
                "unique_visits": 3,
                "timeCreated": datetime(2026, 1, 1),
            },
            {
                "_id": ObjectId("665200000000000000000312"),
                "alias": "shared",
                "owner": {"type": "netid", "_id": "DEV_USER"},
                "deleted": False,
                "viewers": [{"type": "org", "_id": ORG}],
                "editors": [{"type": "org", "_id": ORG}],
                "visits": 3,
                "unique_visits": 2,
                "timeCreated": datetime(2026, 1, 1),
            },
            {
                "_id": ObjectId("665200000000000000000313"),
                "alias": "editorOnly",
                "owner": {"type": "org", "_id": OTHER},
                "deleted": False,
                "viewers": [],
                "editors": [{"type": "org", "_id": ORG}],
                "visits": 9,
                "unique_visits": 4,
            },
            {
                "_id": ObjectId("665200000000000000000314"),
                "alias": "deleted",
                "owner": {"type": "org", "_id": ORG},
                "deleted": True,
                "viewers": [],
                "editors": [],
                "visits": 2,
                "unique_visits": 1,
            },
        ]
    )


@pytest.mark.parametrize("actor", ACTORS)
def test_org_delete_permissions(subjects, actor):
    seed_orgs(subjects)
    seed_org_links(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 204 if actor in ["admin", "facstaff"] else 403
    send(subjects, "DELETE", f"/api/core/org/{ORG}", status)
    _client, db = subjects
    org = db.organizations.find_one({"_id": ORG})
    assert org["deleted"] is (status == 204)
    if status == 204:
        assert org["deleted_by"] == ("DEV_ADMIN" if actor == "admin" else "DEV_FACSTAFF")
        assert isinstance(org["deleted_time"], datetime)
        assert not any(row["role"] == "guest" for row in org["members"])
        assert db.urls.count_documents({"viewers._id": ORG}) == 0
        assert db.urls.count_documents({"editors._id": ORG}) == 0
        assert db.urls.count_documents({"owner._id": ORG, "deleted": True}) == 2
        assert db.urls.find_one({"alias": "shared"})["deleted"] is False
        assert db.urls.find_one({"alias": "editorOnly"})["deleted"] is False


def test_org_delete_guest_roles_and_missing(subjects):
    seed_orgs(subjects)
    authenticate(subjects, "admin")
    _client, db = subjects
    db.users.insert_one(
        {
            "netid": "DEV_GUEST",
            "roles": [{"role": "guest"}, {"role": "whitelisted"}, {"role": "guest", "organization_id": ORG}],
        }
    )
    db.grants.insert_many([{"role": "guest", "entity": "DEV_GUEST"}, {"role": "whitelisted", "entity": "DEV_GUEST"}])
    send(subjects, "DELETE", f"/api/core/org/{ORG}", 204)
    _client, db = subjects
    # Only the grant this organization issued is revoked; the unscoped guest role and independent grants remain.
    assert db.users.find_one({"netid": "DEV_GUEST"})["roles"] == [{"role": "guest"}, {"role": "whitelisted"}]
    assert db.grants.count_documents({"entity": "DEV_GUEST", "role": "whitelisted"}) == 1
    assert db.grants.count_documents({"entity": "DEV_GUEST", "role": "guest"}) == 1
    send(subjects, "DELETE", f"/api/core/org/{ORG}", 204)
    send(subjects, "DELETE", f"/api/core/org/{MISSING}", 204)
    send(subjects, "OPTIONS", f"/api/core/org/{ORG}", 200)
    send(subjects, "POST", f"/api/core/org/{ORG}", 405)
    send(subjects, "DELETE", "/api/core/org/bad", 404)
    send(subjects, "GET", "/api/core/org/bad", 405)


def test_org_delete_write_failure_is_atomic(subjects):
    seed_orgs(subjects)
    seed_org_links(subjects)
    authenticate(subjects, "admin")
    before = []
    _client, db = subjects
    before.append((list(db.organizations.find({})), list(db.urls.find({}))))
    db.command("collMod", "organizations", validator={"deleted": False})
    try:
        send(subjects, "DELETE", f"/api/core/org/{ORG}", 500)
        (_client, db), snapshot = (subjects, before[0])
        assert (list(db.organizations.find({})), list(db.urls.find({}))) == snapshot
    finally:
        _client, db = subjects
        db.command("collMod", "organizations", validator={})


@pytest.mark.parametrize("actor", ACTORS)
def test_org_get_permissions(subjects, actor):
    seed_orgs(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 403 if actor == "blacklisted" else 200
    response = send(subjects, "GET", f"/api/core/org/{ORG}", status)[0]
    if status == 200:
        data = response.json()
        assert data["id"] == str(ORG)
        assert "_id" not in data
        assert data["domains"] == data["access_tokens"] == []
        assert data["role"] == ("admin" if actor == "facstaff" else "guest" if actor == "guest" else "member")
        assert data["timeCreated"] == "2026-01-01T00:00:00+00:00"


def test_org_get_legacy_defaults_deleted_and_methods(subjects):
    seed_orgs(subjects)
    authenticate(subjects, "admin")
    _client, db = subjects
    db.organizations.update_one(
        {"_id": OTHER}, {"$set": {"domains": None, "access_tokens": None, "legacyField": {"keep": True}}}
    )
    response = send(subjects, "GET", f"/api/core/org/{OTHER}", 200)[0]
    assert response.json()["domains"] == response.json()["access_tokens"] == []
    assert response.json()["legacyField"] == {"keep": True}
    send(subjects, "GET", f"/api/core/org/{MISSING}", 404)
    send(subjects, "HEAD", f"/api/core/org/{ORG}", 200)
    send(subjects, "OPTIONS", f"/api/core/org/{ORG}", 200)
    send(subjects, "POST", f"/api/core/org/{ORG}", 405)
    send(subjects, "GET", "/api/core/org/bad", 405)
    send(subjects, "DELETE", "/api/core/org/bad", 404)
    send(subjects, "OPTIONS", "/api/core/org/bad", 404)
    send(subjects, "GET", f"/api/core/org/{ORG}/", 404)
    authenticate(subjects, "user")
    send(subjects, "GET", f"/api/core/org/{OTHER}", 403)
    send(subjects, "GET", f"/api/core/org/{MISSING}", 403)
    response = send(subjects, "GET", "/api/core/org/665200000000000000000303", 200)[0]
    assert response.json()["deleted"] is True


@pytest.mark.parametrize("actor", ACTORS)
def test_org_associated_permissions(subjects, actor):
    seed_orgs(subjects)
    seed_org_links(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 200 if actor in {"admin", "facstaff"} else 403
    response = send(subjects, "GET", f"/api/core/org/{ORG}/hasAssociatedUrls", status)[0]
    if status == 200:
        assert response.json() == {"hasAssociatedUrls": True}


def test_org_associated_scope_and_methods(subjects):
    seed_orgs(subjects)
    seed_org_links(subjects)
    authenticate(subjects, "admin")
    path = f"/api/core/org/{ORG}/hasAssociatedUrls"
    for field in ["owner", "viewers", "editors"]:
        _client, db = subjects
        db.urls.delete_many({})
        db.urls.insert_one({"deleted": True, field: {"_id": ORG} if field == "owner" else [{"_id": ORG}]})
        assert send(subjects, "GET", path, 200)[0].json() == {"hasAssociatedUrls": True}
    _client, db = subjects
    db.urls.delete_many({})
    assert send(subjects, "GET", path, 200)[0].json() == {"hasAssociatedUrls": False}
    assert send(subjects, "GET", f"/api/core/org/{MISSING}/hasAssociatedUrls", 200)[0].json() == {
        "hasAssociatedUrls": False
    }
    send(subjects, "HEAD", path, 200)
    send(subjects, "OPTIONS", path, 200)
    send(subjects, "POST", path, 405)
    send(subjects, "GET", "/api/core/org/bad/hasAssociatedUrls", 404)
    authenticate(subjects, "facstaff")
    send(subjects, "GET", f"/api/core/org/{MISSING}/hasAssociatedUrls", 403)


@pytest.mark.parametrize("actor", ACTORS)
def test_org_validate_name_permissions(subjects, actor):
    seed_orgs(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 403 if actor == "blacklisted" else 200
    send(subjects, "POST", "/api/core/org/validate_name", status, json={"name": "MainOrg"})


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("MainOrg", {"valid": False, "reason": "That name is already taken."}),
        ("DeletedOrg", {"valid": False, "reason": "That name is already taken."}),
        ("available", {"valid": True}),
        ("", {"valid": True}),
        ("!<>", {"valid": True}),
    ],
)
def test_org_validate_name_result(subjects, name, expected):
    seed_orgs(subjects)
    authenticate(subjects, "user")
    send(subjects, "POST", "/api/core/org/validate_name", 200, expected, json={"name": name})


@pytest.mark.parametrize("body", [None, [], {}, {"name": 3}, {"name": "x", "extra": True}])
def test_org_validate_name_schema_before_auth(subjects, body):
    send(
        subjects,
        "POST",
        "/api/core/org/validate_name",
        400,
        content=__import__("json").dumps(body),
        headers={"Content-Type": "application/json"},
    )


def test_org_validate_name_methods(subjects):
    send(subjects, "OPTIONS", "/api/core/org/validate_name", 200)
    send(subjects, "GET", "/api/core/org/validate_name", 405)


@pytest.fixture(scope="module")
def org_directory_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("org-directory"),
        SHRUNK_LDAP_URI="ldap://shrunk-e2e",
        SHRUNK_LDAP_QUERY_STR="uid={}",
    ) as pair:
        yield pair


@pytest.mark.parametrize("actor", ACTORS)
def test_org_validate_netid_permissions(subjects, actor):
    authenticate(subjects, actor)
    status = 401 if actor is None else 403 if actor == "blacklisted" else 200
    send(subjects, "POST", "/api/core/org/validate_netid", status, json={"netid": "DEV_NEW"})


@pytest.mark.parametrize(
    ("netid", "valid"),
    [
        ("DEV_NEW", True),
        ("dev_new", True),
        ("directoryuser", True),
        ("directoryguest", True),
        ("missing", False),
        ("serverdown", False),
        ("", False),
    ],
)
def test_org_validate_netid_directory(org_directory_servers, netid, valid):
    with isolated(org_directory_servers) as subjects:
        authenticate(subjects, "user")
        expected = {"valid": True} if valid else {"valid": False, "reason": "That NetID is not valid."}
        send(subjects, "POST", "/api/core/org/validate_netid", 200, expected, json={"netid": netid})


def test_org_validate_netid_stored_schema_and_methods(subjects):
    authenticate(subjects, "user")
    _client, db = subjects
    db.users.insert_one({"netid": "stored-user", "roles": []})
    send(subjects, "POST", "/api/core/org/validate_netid", 200, {"valid": True}, json={"netid": "stored-user"})
    for body in [None, [], {}, {"netid": 3}, {"netid": "x", "extra": True}]:
        send(
            subjects,
            "POST",
            "/api/core/org/validate_netid",
            400,
            content=__import__("json").dumps(body),
            headers={"Content-Type": "application/json"},
        )
    client, _db = subjects
    client.cookies.clear()
    send(subjects, "POST", "/api/core/org/validate_netid", 400, json={})
    send(subjects, "OPTIONS", "/api/core/org/validate_netid", 200)
    send(subjects, "GET", "/api/core/org/validate_netid", 405)


@pytest.mark.parametrize("actor", ACTORS)
def test_org_validate_guest_permissions(subjects, actor):
    authenticate(subjects, actor)
    status = 401 if actor is None else 403 if actor == "blacklisted" else 200
    send(subjects, "POST", "/api/core/org/validate_guest", status, json={"netid": "DEV_NEW"})


@pytest.mark.parametrize(
    ("netid", "valid"),
    [
        ("DEV_NEW", True),
        ("dev_new", True),
        ("directoryuser", False),
        ("directoryguest", True),
        ("missing", False),
        ("serverdown", False),
        ("", False),
    ],
)
def test_org_validate_guest_directory(org_directory_servers, netid, valid):
    with isolated(org_directory_servers) as subjects:
        authenticate(subjects, "user")
        expected = {"valid": True} if valid else {"valid": False, "reason": "That NetID does not have the guest role."}
        send(subjects, "POST", "/api/core/org/validate_guest", 200, expected, json={"netid": netid})


def test_org_validate_guest_stored_schema_and_methods(subjects):
    authenticate(subjects, "user")
    _client, db = subjects
    db.users.insert_one({"netid": "stored-user", "roles": [{"role": "guest"}]})
    send(
        subjects,
        "POST",
        "/api/core/org/validate_guest",
        200,
        {"valid": False, "reason": "That NetID does not have the guest role."},
        json={"netid": "stored-user"},
    )
    for body in [None, [], {}, {"netid": 3}, {"netid": "x", "extra": True}]:
        send(
            subjects,
            "POST",
            "/api/core/org/validate_guest",
            400,
            content=__import__("json").dumps(body),
            headers={"Content-Type": "application/json"},
        )
    client, _db = subjects
    client.cookies.clear()
    send(subjects, "POST", "/api/core/org/validate_guest", 400, json={})
    send(subjects, "OPTIONS", "/api/core/org/validate_guest", 200)
    send(subjects, "GET", "/api/core/org/validate_guest", 405)


@pytest.mark.parametrize("actor", ACTORS)
def test_org_valid_permissions_access(subjects, actor):
    authenticate(subjects, actor)
    status = 401 if actor is None else 403 if actor == "blacklisted" else 200
    response = send(subjects, "GET", "/api/core/org/valid-permissions", status)[0]
    if status == 200:
        assert response.json() == {
            "permissions": [
                "read:users",
                "read:organizations",
                "create:organizations",
                "read:links",
                "create:links",
                "update:links",
                "read:tracking-pixels",
                "create:tracking-pixels",
            ]
        }


def test_org_valid_permissions_methods(subjects):
    authenticate(subjects, "user")
    send(subjects, "HEAD", "/api/core/org/valid-permissions", 200)
    send(subjects, "OPTIONS", "/api/core/org/valid-permissions", 200)
    send(subjects, "POST", "/api/core/org/valid-permissions", 405)


@pytest.mark.parametrize("actor", ACTORS)
def test_org_put_member_permissions(subjects, actor):
    seed_orgs(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 204 if actor in {"facstaff", "admin"} else 403
    send(subjects, "PUT", f"/api/core/org/{ORG}/member/NEW_MEMBER", status)
    _client, db = subjects
    members = db.organizations.find_one({"_id": ORG})["members"]
    assert any(m["netid"] == "NEW_MEMBER" for m in members) == (status == 204)


def test_org_put_member_idempotence_and_missing(subjects):
    seed_orgs(subjects)
    authenticate(subjects, "admin")
    path = f"/api/core/org/{ORG}/member/UNKNOWN_NETID"
    send(subjects, "PUT", path, 204)
    snapshots = [subjects[1].organizations.find_one({"_id": ORG})["members"]]
    send(subjects, "PUT", path, 204)
    (_client, db), snapshot = (subjects, snapshots[0])
    assert db.organizations.find_one({"_id": ORG})["members"] == snapshot
    send(subjects, "PUT", f"/api/core/org/{MISSING}/member/NEW", 204)
    send(subjects, "OPTIONS", path, 200)
    send(subjects, "GET", path, 405)
    send(subjects, "PUT", "/api/core/org/bad/member/NEW", 404)
    send(subjects, "DELETE", "/api/core/org/bad/member/NEW", 405)


def test_org_put_member_known_guest_constraints(subjects):
    seed_orgs(subjects)
    authenticate(subjects, "facstaff")
    _client, db = subjects
    db.users.insert_one(
        {
            "netid": "DEV_NEW_GUEST",
            "roles": [{"role": "guest", "granted_by": "manual"}, {"role": "whitelisted", "granted_by": "manual"}],
        }
    )
    send(subjects, "PUT", f"/api/core/org/{ORG}/member/DEV_NEW_GUEST", 204)
    before = []
    _client, db = subjects
    member = next(m for m in db.organizations.find_one({"_id": ORG})["members"] if m["netid"] == "DEV_NEW_GUEST")
    assert member["role"] == "guest"
    before.append(db.users.find_one({"netid": "DEV_NEW_GUEST"}))
    send(subjects, "PUT", f"/api/core/org/{ORG}/member/DEV_NEW_GUEST", 204)
    authenticate(subjects, "admin")
    send(subjects, "PUT", f"/api/core/org/{OTHER}/member/DEV_NEW_GUEST", 400)
    (_client, db), snapshot = (subjects, before[0])
    assert db.users.find_one({"netid": "DEV_NEW_GUEST"}) == snapshot
    assert not any(m["netid"] == "DEV_NEW_GUEST" for m in db.organizations.find_one({"_id": OTHER})["members"])


@pytest.mark.parametrize("actor", ACTORS)
def test_org_delete_member_permissions(subjects, actor):
    seed_orgs(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 204 if actor in {"facstaff", "admin", "user"} else 403
    send(subjects, "DELETE", f"/api/core/org/{ORG}/member/DEV_USER", status)
    _client, db = subjects
    assert any(m["netid"] == "DEV_USER" for m in db.organizations.find_one({"_id": ORG})["members"]) == (status != 204)


def test_org_delete_member_last_admin_missing_and_methods(subjects):
    seed_orgs(subjects)
    authenticate(subjects, "admin")
    send(subjects, "DELETE", f"/api/core/org/{ORG}/member/DEV_FACSTAFF", 400)
    send(subjects, "DELETE", f"/api/core/org/{ORG}/member/NOT_THERE", 204)
    send(subjects, "DELETE", f"/api/core/org/{MISSING}/member/NOT_THERE", 204)
    send(subjects, "DELETE", f"/api/core/org/{ORG}/member/DEV_USER", 204)
    send(subjects, "DELETE", f"/api/core/org/{ORG}/member/DEV_USER", 204)
    path = f"/api/core/org/{ORG}/member/NOT_THERE"
    send(subjects, "OPTIONS", path, 200)
    send(subjects, "GET", path, 405)
    send(subjects, "DELETE", "/api/core/org/bad/member/NEW", 405)
    send(subjects, "PUT", "/api/core/org/bad/member/NEW", 404)


def test_org_delete_member_guest_role_cleanup(subjects):
    seed_orgs(subjects)
    authenticate(subjects, "guest")
    _client, db = subjects
    db.users.update_one(
        {"netid": "DEV_GUEST"},
        {
            "$push": {
                "roles": {
                    "$each": [
                        {"role": "whitelisted", "granted_by": "manual"},
                        {"role": "guest", "organization_id": ORG},
                    ]
                }
            }
        },
    )
    send(subjects, "DELETE", f"/api/core/org/{ORG}/member/DEV_GUEST", 204)
    _client, db = subjects
    roles = db.users.find_one({"netid": "DEV_GUEST"})["roles"]
    # The organization-scoped grant is revoked; the unscoped guest role and the manual grant remain.
    assert [r["role"] for r in roles] == ["guest", "whitelisted"]
    assert not any("organization_id" in r for r in roles)


def test_org_delete_member_failure_rolls_back(subjects):
    seed_orgs(subjects)
    authenticate(subjects, "guest")
    before = []
    _client, db = subjects
    db.users.update_one({"netid": "DEV_GUEST"}, {"$push": {"roles": {"role": "guest", "organization_id": ORG}}})
    before.append((db.organizations.find_one({"_id": ORG}), db.users.find_one({"netid": "DEV_GUEST"})))
    # Revoking the scoped grant would violate this validator, so the whole removal must roll back.
    db.command("collMod", "users", validator={"roles.organization_id": {"$exists": True}})
    try:
        send(subjects, "DELETE", f"/api/core/org/{ORG}/member/DEV_GUEST", 500)
        (_client, db), snapshot = (subjects, before[0])
        assert (db.organizations.find_one({"_id": ORG}), db.users.find_one({"netid": "DEV_GUEST"})) == snapshot
    finally:
        _client, db = subjects
        db.command("collMod", "users", validator={})


def test_org_delete_member_concurrent_last_admin(subjects):
    from concurrent.futures import ThreadPoolExecutor

    seed_orgs(subjects)
    authenticate(subjects, "admin")
    client, db = subjects
    db.organizations.update_one(
        {"_id": ORG}, {"$set": {"members.$[member].role": "admin"}}, array_filters=[{"member.netid": "DEV_USER"}]
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(
            pool.map(lambda netid: client.delete(f"/api/core/org/{ORG}/member/{netid}"), ["DEV_USER", "DEV_FACSTAFF"])
        )
    assert sorted(r.status_code for r in replies) == [204, 400]
    assert sum(m["role"] == "admin" for m in db.organizations.find_one({"_id": ORG})["members"]) == 1


@pytest.mark.parametrize("actor", ACTORS)
def test_org_patch_member_permissions(subjects, actor):
    seed_orgs(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 204 if actor in {"facstaff", "admin"} else 403
    send(subjects, "PATCH", f"/api/core/org/{ORG}/member/DEV_USER", status, json={"role": "admin"})
    _client, db = subjects
    member = next(m for m in db.organizations.find_one({"_id": ORG})["members"] if m["netid"] == "DEV_USER")
    assert member["role"] == ("admin" if status == 204 else "member")


@pytest.mark.parametrize("role", ["member", "guest"])
def test_org_patch_member_last_admin(subjects, role):
    seed_orgs(subjects)
    authenticate(subjects, "admin")
    send(subjects, "PATCH", f"/api/core/org/{ORG}/member/DEV_FACSTAFF", 400, json={"role": role})
    _client, db = subjects
    assert (
        next(m for m in db.organizations.find_one({"_id": ORG})["members"] if m["netid"] == "DEV_FACSTAFF")["role"]
        == "admin"
    )


def test_org_patch_member_guest_conversion_preserves_roles(subjects):
    seed_orgs(subjects)
    authenticate(subjects, "admin")
    _client, db = subjects
    db.users.insert_one({"netid": "DEV_PWR_USER", "roles": [{"role": "power_user", "granted_by": "manual"}]})
    path = f"/api/core/org/{ORG}/member/DEV_PWR_USER"
    send(subjects, "PATCH", path, 204, json={"role": "guest"})
    _client, db = subjects
    target = db.users.find_one({"netid": "DEV_PWR_USER"})
    assert [r["role"] for r in target["roles"]] == ["power_user", "guest"]
    assert target["roles"][1]["granted_by"] == "DEV_ADMIN"
    send(subjects, "PATCH", path, 204, json={"role": "member"})
    _client, db = subjects
    assert [r["role"] for r in db.users.find_one({"netid": "DEV_PWR_USER"})["roles"]] == ["power_user"]
    send(subjects, "PATCH", f"/api/core/org/{ORG}/member/DEV_USER", 400, json={"role": "guest"})


@pytest.mark.parametrize(("netid", "status"), [("directoryuser", 400), ("directoryguest", 204)])
def test_org_patch_member_guest_eligibility(org_directory_servers, netid, status):
    with isolated(org_directory_servers) as subjects:
        seed_orgs(subjects)
        authenticate(subjects, "admin")
        _client, db = subjects
        db.organizations.update_one({"_id": ORG}, {"$push": {"members": {"netid": netid, "role": "member"}}})
        send(subjects, "PATCH", f"/api/core/org/{ORG}/member/{netid}", status, json={"role": "guest"})


def test_org_patch_member_schema_noop_and_methods(subjects):
    seed_orgs(subjects)
    path = f"/api/core/org/{ORG}/member/DEV_USER"
    for body in [None, [], {"role": "invalid"}, {"role": None}, {"extra": True}]:
        send(
            subjects,
            "PATCH",
            path,
            400,
            content=__import__("json").dumps(body),
            headers={"Content-Type": "application/json"},
        )
    authenticate(subjects, "admin")
    before = [subjects[1].organizations.find_one({"_id": ORG})]
    send(subjects, "PATCH", path, 204, json={})
    send(subjects, "PATCH", f"/api/core/org/{MISSING}/member/NEW", 204, json={"role": "admin"})
    (_client, db), snapshot = (subjects, before[0])
    assert db.organizations.find_one({"_id": ORG}) == snapshot
    send(subjects, "OPTIONS", path, 200)
    send(subjects, "GET", path, 405)
    send(subjects, "PATCH", "/api/core/org/bad/member/NEW", 405, json={"role": "admin"})


@pytest.mark.parametrize("actor", ACTORS)
def test_org_put_guest_permissions(subjects, actor):
    seed_orgs(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 204 if actor in {"admin", "facstaff"} else 403
    send(subjects, "PUT", f"/api/core/org/{ORG}/guest/DEV_NEW_GUEST", status)
    _client, db = subjects
    target = db.users.find_one({"netid": "DEV_NEW_GUEST"})
    assert bool(target) == (status == 204)
    if target:
        assert [r["role"] for r in target["roles"]] == ["guest"]
        assert target["roles"][0]["granted_by"] == ("DEV_ADMIN" if actor == "admin" else "DEV_FACSTAFF")


@pytest.mark.parametrize(
    ("netid", "status"), [("directoryguest", 204), ("directoryuser", 400), ("missing", 400), ("serverdown", 400)]
)
def test_org_put_guest_directory(org_directory_servers, netid, status):
    with isolated(org_directory_servers) as subjects:
        seed_orgs(subjects)
        authenticate(subjects, "facstaff")
        reply = send(subjects, "PUT", f"/api/core/org/{ORG}/guest/{netid}", status)[0]
        if status == 400:
            assert reply.text == "That NetID does not have the guest role."


def test_org_put_guest_conflicts_and_methods(subjects):
    seed_orgs(subjects)
    authenticate(subjects, "facstaff")
    send(subjects, "PUT", f"/api/core/org/{ORG}/guest/DEV_NEW_GUEST", 204)
    send(subjects, "PUT", f"/api/core/org/{ORG}/guest/DEV_NEW_GUEST", 400)
    authenticate(subjects, "admin")
    send(subjects, "PUT", f"/api/core/org/{OTHER}/guest/DEV_NEW_GUEST", 400)
    send(subjects, "PUT", f"/api/core/org/{ORG}/guest/DEV_USER", 400)
    send(subjects, "PUT", f"/api/core/org/{MISSING}/guest/DEV_OTHER_GUEST", 204)
    path = f"/api/core/org/{ORG}/guest/DEV_NEW_GUEST"
    send(subjects, "OPTIONS", path, 200)
    send(subjects, "GET", path, 405)
    send(subjects, "PUT", "/api/core/org/bad/guest/DEV_NEW_GUEST", 404)


def test_org_put_guest_role_failure_rolls_back(subjects):
    seed_orgs(subjects)
    authenticate(subjects, "facstaff")
    _client, db = subjects
    db.command("collMod", "users", validator={"roles.role": {"$ne": "guest"}})
    try:
        send(subjects, "PUT", f"/api/core/org/{ORG}/guest/DEV_NEW_GUEST", 500)
        _client, db = subjects
        assert db.users.find_one({"netid": "DEV_NEW_GUEST"}) is None
        assert not any(m["netid"] == "DEV_NEW_GUEST" for m in db.organizations.find_one({"_id": ORG})["members"])
    finally:
        _client, db = subjects
        db.command("collMod", "users", validator={})


def test_org_put_guest_concurrent_organizations(subjects):
    from concurrent.futures import ThreadPoolExecutor

    seed_orgs(subjects)
    authenticate(subjects, "admin")
    client, db = subjects
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda org: client.put(f"/api/core/org/{org}/guest/DEV_NEW_GUEST"), [ORG, OTHER]))
    assert sorted(r.status_code for r in replies) == [204, 400]
    assert db.organizations.count_documents({"members.netid": "DEV_NEW_GUEST", "deleted": False}) == 1
    assert [r["role"] for r in db.users.find_one({"netid": "DEV_NEW_GUEST"})["roles"]] == ["guest"]


@pytest.mark.parametrize("actor", ACTORS)
def test_org_rename_permissions(subjects, actor):
    seed_orgs(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 200 if actor in {"admin", "facstaff"} else 403
    reply = send(subjects, "PUT", f"/api/core/org/{ORG}/rename/Updated", status)[0]
    if status == 200:
        assert reply.json()["name"] == "Updated"
        assert reply.json()["_id"] == str(ORG)
        assert "id" not in reply.json()
    _client, db = subjects
    assert db.organizations.find_one({"_id": ORG})["name"] == ("Updated" if status == 200 else "MainOrg")


def test_org_rename_taken_missing_and_methods(subjects):
    seed_orgs(subjects)
    authenticate(subjects, "admin")
    send(subjects, "PUT", f"/api/core/org/{ORG}/rename/OtherOrg", 403)
    send(subjects, "PUT", f"/api/core/org/{ORG}/rename/MainOrg", 403)
    send(subjects, "PUT", f"/api/core/org/{MISSING}/rename/New", 404)
    path = f"/api/core/org/{ORG}/rename/Updated"
    _client, db = subjects
    db.organizations.update_one({"_id": ORG}, {"$set": {"legacyField": True}})
    assert send(subjects, "PUT", path, 200)[0].json()["legacyField"] is True
    send(subjects, "OPTIONS", path, 200)
    send(subjects, "GET", path, 405)
    send(subjects, "PUT", "/api/core/org/bad/rename/New", 404)


@pytest.mark.parametrize("actor", ACTORS)
def test_org_links_permissions_and_capabilities(subjects, actor):
    seed_orgs(subjects)
    seed_org_links(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 403 if actor == "blacklisted" else 200
    reply = send(subjects, "GET", f"/api/core/org/{ORG}/links", status)[0]
    if status == 200:
        rows = reply.json()
        assert [r["alias"] for r in rows] == ["owned", "shared"]
        owned, shared = rows
        assert owned["owner"]["org_name"] == "MainOrg"
        assert owned["role"] == "owner"
        assert shared["role"] == "editor"
        assert owned["canEdit"] is shared["canEdit"] is True
        assert owned["canDelete"] == (actor in {"admin", "facstaff"})
        assert owned["canTransfer"] is True
        assert shared["canDelete"] == shared["canTransfer"] == (actor in {"admin", "user"})
        assert owned["timeCreated"] == "2026-01-01T00:00:00+00:00"


def test_org_links_scope_legacy_fields_and_methods(subjects):
    seed_orgs(subjects)
    seed_org_links(subjects)
    authenticate(subjects, "user")
    _client, db = subjects
    db.urls.insert_many(
        [
            {
                "_id": ObjectId("665200000000000000000315"),
                "alias": "viewer",
                "owner": {"type": "org", "_id": OTHER},
                "viewers": [{"_id": ORG}],
                "editors": [],
                "deleted": False,
                "legacyField": {"keep": True},
            },
            {
                "_id": ObjectId("665200000000000000000316"),
                "alias": "pixel",
                "owner": {"type": "org", "_id": ORG},
                "viewers": [],
                "editors": [],
                "deleted": False,
                "is_tracking_pixel_link": True,
            },
            {
                "_id": ObjectId("665200000000000000000317"),
                "alias": "who-secret",
                "owner": {"type": "org", "_id": ORG},
                "viewers": [],
                "editors": [],
                "deleted": False,
            },
        ]
    )
    rows = send(subjects, "GET", f"/api/core/org/{ORG}/links", 200)[0].json()
    assert [r["alias"] for r in rows] == ["owned", "shared", "viewer", "pixel"]
    viewer = next(r for r in rows if r["alias"] == "viewer")
    assert viewer["legacyField"] == {"keep": True}
    assert viewer["role"] == "viewer"
    assert viewer["canEdit"] is False
    assert viewer["canDelete"] is viewer["canTransfer"] is False
    send(subjects, "GET", f"/api/core/org/{OTHER}/links", 403)
    send(subjects, "GET", f"/api/core/org/{MISSING}/links", 404)
    path = f"/api/core/org/{ORG}/links"
    send(subjects, "HEAD", path, 200)
    send(subjects, "OPTIONS", path, 200)
    send(subjects, "POST", path, 405)
    send(subjects, "GET", "/api/core/org/bad/links", 404)
    authenticate(subjects, "admin")
    _client, db = subjects
    db.urls.delete_many({})
    assert send(subjects, "GET", f"/api/core/org/{OTHER}/links", 200)[0].json() == []


def test_org_links_streams_multiple_batches(subjects):
    seed_orgs(subjects)
    _, db = subjects
    db.urls.insert_many(
        {
            "alias": f"org-batch-{index}",
            "owner": {"type": "org", "_id": ORG},
            "viewers": [],
            "editors": [],
            "deleted": False,
        }
        for index in range(600)
    )
    authenticate(subjects, "facstaff")
    rows = send(subjects, "GET", f"/api/core/org/{ORG}/links", 200)[0].json()
    assert len(rows) == 600
    assert {row["alias"] for row in rows} == {f"org-batch-{index}" for index in range(600)}
    assert all(row["canDelete"] and row["canTransfer"] for row in rows)
    path = f"/api/core/org/{ORG}/links/search"
    first = send(subjects, "POST", path, 200, json={"skip": 0, "limit": 10})[0].json()
    second = send(subjects, "POST", path, 200, json={"skip": 10, "limit": 10})[0].json()
    assert first["count"] == second["count"] == 600
    assert len(first["results"]) == len(second["results"]) == 10
    assert {row["_id"] for row in first["results"]}.isdisjoint(row["_id"] for row in second["results"])


def test_org_link_search_bounds_results_and_preserves_filters(subjects):
    seed_orgs(subjects)
    seed_org_links(subjects)
    _, db = subjects
    db.urls.update_one({"alias": "owned"}, {"$set": {"title": "apple", "long_url": "https://one.test"}})
    db.urls.update_one({"alias": "shared"}, {"$set": {"title": "Banana", "long_url": "https://two.test"}})
    authenticate(subjects, "user")
    path = f"/api/core/org/{ORG}/links/search"
    first = send(subjects, "POST", path, 200, json={"sort_key": "title", "sort_order": "ascending", "limit": 1})[
        0
    ].json()
    second = send(
        subjects, "POST", path, 200, json={"sort_key": "title", "sort_order": "ascending", "limit": 1, "skip": 1}
    )[0].json()
    assert first["count"] == second["count"] == 2
    assert [first["results"][0]["alias"], second["results"][0]["alias"]] == ["owned", "shared"]
    filtered = send(subjects, "POST", path, 200, json={"roles": ["editor"], "title": "banana"})[0].json()
    assert filtered["count"] == 1
    assert filtered["results"][0]["alias"] == "shared"
    assert filtered["results"][0]["canTransfer"] is True
    literal = send(subjects, "POST", path, 200, json={"title": "["})[0].json()
    assert literal == {"count": 0, "results": []}
    send(subjects, "POST", path, 400, json={"limit": 101})
    send(subjects, "POST", path, 400, json={"skip": 2**63})
    for field in ("begin_time", "end_time"):
        error = send(subjects, "POST", path, 400, json={field: 1700000000})[0].json()["error"]
        assert error["code"] == "INVALID_REQUEST"
        assert field in error["fields"]
    send(subjects, "POST", f"/api/core/org/{OTHER}/links/search", 403, json={})
    send(subjects, "POST", path, 403, json={"show_deleted": True})
    authenticate(subjects, "facstaff")
    assert send(subjects, "POST", path, 200, json={"show_deleted": True})[0].json()["count"] == 3


def test_org_link_search_date_expiration_pixel_and_deleted_filters(subjects):
    seed_orgs(subjects)
    seed_org_links(subjects)
    _, db = subjects
    db.urls.update_one({"alias": "owned"}, {"$set": {"expiration_time": datetime(2020, 1, 1)}})
    db.urls.update_one({"alias": "shared"}, {"$set": {"is_tracking_pixel_link": True}})
    authenticate(subjects, "admin")
    path = f"/api/core/org/{ORG}/links/search"
    assert send(subjects, "POST", path, 200, json={})[0].json()["count"] == 0
    expired = send(subjects, "POST", path, 200, json={"show_expired": True})[0].json()
    assert [row["alias"] for row in expired["results"]] == ["owned"]
    pixel = send(subjects, "POST", path, 200, json={"show_type": "tracking_pixels"})[0].json()
    assert [row["alias"] for row in pixel["results"]] == ["shared"]
    deleted = send(subjects, "POST", path, 200, json={"show_expired": True, "show_deleted": True})[0].json()
    assert {row["alias"] for row in deleted["results"]} == {"owned", "deleted"}
    outside = send(subjects, "POST", path, 200, json={"show_expired": True, "begin_time": "2027-01-01T00:00:00Z"})[
        0
    ].json()
    assert outside["count"] == 0


@pytest.mark.parametrize("actor", ACTORS)
def test_org_stats_permissions(subjects, actor):
    seed_orgs(subjects)
    seed_org_links(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 403 if actor == "blacklisted" else 200
    reply = send(subjects, "GET", f"/api/core/org/{ORG}/stats", status)[0]
    if status == 200:
        assert reply.json() == {"total_links": 3, "total_visits": 10, "unique_visits": 6}


def test_org_stats_empty_missing_and_methods(subjects):
    seed_orgs(subjects)
    authenticate(subjects, "admin")
    path = f"/api/core/org/{ORG}/stats"
    send(subjects, "GET", path, 200, {"total_links": 0, "total_visits": 0, "unique_visits": 0})
    send(subjects, "GET", f"/api/core/org/{MISSING}/stats", 404)
    send(subjects, "HEAD", path, 200)
    send(subjects, "OPTIONS", path, 200)
    send(subjects, "POST", path, 405)
    send(subjects, "GET", "/api/core/org/bad/stats", 404)
    authenticate(subjects, "user")
    send(subjects, "GET", f"/api/core/org/{OTHER}/stats", 403)


def seed_member_analytics(subjects):
    seed_orgs(subjects)
    seed_org_links(subjects)
    _client, db = subjects
    db.urls.insert_many(
        [
            {
                "_id": ObjectId("665200000000000000000321"),
                "owner": {"type": "netid", "_id": "DEV_USER"},
                "visits": 4,
                "unique_visits": 2,
                "deleted": True,
                "is_tracking_pixel_link": True,
            },
            {"_id": ObjectId("665200000000000000000322"), "netid": "DEV_USER", "visits": 3, "unique_visits": 1},
            {
                "_id": ObjectId("665200000000000000000323"),
                "netid": "DEV_USER",
                "owner": {"type": "netid", "_id": "OTHER"},
                "visits": 99,
                "unique_visits": 99,
            },
            {
                "_id": ObjectId("665200000000000000000324"),
                "netid": "DEV_USER",
                "owner": {"type": "org", "_id": ORG},
                "visits": 99,
                "unique_visits": 99,
            },
        ]
    )
    db.visits.insert_many(
        [
            {"link_id": ObjectId("665200000000000000000321"), "country_code": "US", "state_code": "NJ"},
            {"link_id": ObjectId("665200000000000000000322"), "country_code": "CA"},
            {"link_id": ObjectId("665200000000000000000323"), "country_code": "XX"},
            {"link_id": ObjectId("665200000000000000000324"), "country_code": "YY"},
            {"link_id": ObjectId("665200000000000000000312"), "country_code": "US", "state_code": "NY"},
        ]
    )


@pytest.mark.parametrize("actor", ACTORS)
def test_org_visits_permissions_and_scope(subjects, actor):
    seed_member_analytics(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 200 if actor in {"admin", "facstaff"} else 403
    reply = send(subjects, "GET", f"/api/core/org/{ORG}/stats/visits", status)[0]
    if status == 200:
        assert reply.json() == {
            "visits": [
                {"netid": "DEV_FACSTAFF", "total_visits": 0, "unique_visits": 0},
                {"netid": "DEV_USER", "total_visits": 10, "unique_visits": 5},
                {"netid": "DEV_PWR_USER", "total_visits": 0, "unique_visits": 0},
                {"netid": "DEV_GUEST", "total_visits": 0, "unique_visits": 0},
            ]
        }


def test_org_visits_empty_missing_and_methods(subjects):
    seed_orgs(subjects)
    authenticate(subjects, "admin")
    reply = send(subjects, "GET", f"/api/core/org/{ORG}/stats/visits", 200)[0]
    assert all(row["total_visits"] == row["unique_visits"] == 0 for row in reply.json()["visits"])
    send(subjects, "GET", f"/api/core/org/{MISSING}/stats/visits", 200, {"visits": []})
    path = f"/api/core/org/{ORG}/stats/visits"
    send(subjects, "HEAD", path, 200)
    send(subjects, "OPTIONS", path, 200)
    send(subjects, "POST", path, 405)
    send(subjects, "GET", "/api/core/org/bad/stats/visits", 404)
    authenticate(subjects, "facstaff")
    send(subjects, "GET", f"/api/core/org/{MISSING}/stats/visits", 403)


@pytest.mark.parametrize("actor", ACTORS)
def test_org_geoip_permissions_and_scope(subjects, actor):
    seed_member_analytics(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 200 if actor in {"admin", "facstaff"} else 403
    reply = send(subjects, "GET", f"/api/core/org/{ORG}/stats/geoip", status)[0]
    if status == 200:
        assert reply.json() == {
            "geoip": {
                "us": [{"code": "NJ", "value": 1}, {"code": "NY", "value": 1}],
                "world": [{"code": "CA", "value": 1}, {"code": "US", "value": 2}],
            }
        }


def test_org_geoip_empty_missing_and_methods(subjects):
    seed_orgs(subjects)
    authenticate(subjects, "admin")
    empty = {"geoip": {"us": [], "world": []}}
    path = f"/api/core/org/{ORG}/stats/geoip"
    send(subjects, "GET", path, 200, empty)
    send(subjects, "GET", f"/api/core/org/{MISSING}/stats/geoip", 200, empty)
    send(subjects, "HEAD", path, 200)
    send(subjects, "OPTIONS", path, 200)
    send(subjects, "POST", path, 405)
    send(subjects, "GET", "/api/core/org/bad/stats/geoip", 404)
    authenticate(subjects, "facstaff")
    send(subjects, "GET", f"/api/core/org/{MISSING}/stats/geoip", 403)


@pytest.mark.parametrize("actor", ACTORS)
def test_org_domain_put_permissions(subjects, actor):
    seed_orgs(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 204 if actor == "admin" else 403
    send(subjects, "PUT", "/api/core/org/domain", status, json={"org_name": "MainOrg", "domain_name": "example"})
    _client, db = subjects
    domains = db.organizations.find_one({"_id": ORG})["domains"]
    assert len(domains) == (1 if status == 204 else 0)
    if domains:
        assert domains[0]["domain"] == "example"
        assert isinstance(domains[0]["timeCreated"], datetime)


@pytest.mark.parametrize("domain", ["go", "shrunk", "localhost", "localhost-any"])
def test_org_domain_put_reserved(subjects, domain):
    seed_orgs(subjects)
    authenticate(subjects, "admin")
    reply = send(subjects, "PUT", "/api/core/org/domain", 500, json={"org_name": "MainOrg", "domain_name": domain})[0]
    assert reply.json()["error"]["code"] == "DOMAIN_CREATION_FAILED"


def test_org_domain_put_body_duplicates_and_methods(subjects):
    seed_orgs(subjects)
    send(subjects, "PUT", "/api/core/org/domain", 401, json={})
    authenticate(subjects, "user")
    for body in [None, [], {}, {"org_name": "MainOrg"}, {"org_name": "", "domain_name": "x"}]:
        send(
            subjects,
            "PUT",
            "/api/core/org/domain",
            400,
            content=__import__("json").dumps(body),
            headers={"Content-Type": "application/json"},
        )
    send(
        subjects,
        "PUT",
        "/api/core/org/domain",
        400,
        content='{"org_name":"MainOrg","domain_name":"x"}',
        headers={"Content-Type": "text/example+json"},
    )
    authenticate(subjects, "admin")
    send(
        subjects,
        "PUT",
        "/api/core/org/domain",
        204,
        json={"org_name": "MainOrg", "domain_name": "example", "extra": True},
    )
    send(subjects, "PUT", "/api/core/org/domain", 500, json={"org_name": "OtherOrg", "domain_name": "example"})
    send(subjects, "PUT", "/api/core/org/domain", 500, json={"org_name": "missing", "domain_name": "new"})
    send(subjects, "PUT", "/api/core/org/domain", 500, json={"org_name": "MainOrg", "domain_name": 3})
    send(subjects, "OPTIONS", "/api/core/org/domain", 200)
    send(subjects, "GET", "/api/core/org/domain", 405)


@pytest.mark.parametrize("actor", ACTORS)
def test_org_domain_delete_permissions(subjects, actor):
    seed_orgs(subjects)
    _client, db = subjects
    db.organizations.update_one(
        {"_id": ORG},
        {"$set": {"domains": [{"domain": "example", "timeCreated": datetime(2026, 1, 1)}, {"domain": "keep"}]}},
    )
    authenticate(subjects, actor)
    status = 401 if actor is None else 204 if actor == "admin" else 403
    send(subjects, "DELETE", "/api/core/org/domain", status, json={"org_name": "MainOrg", "domain_name": "example"})
    _client, db = subjects
    domains = db.organizations.find_one({"_id": ORG})["domains"]
    assert [d["domain"] for d in domains] == (["keep"] if status == 204 else ["example", "keep"])


def test_org_domain_delete_body_missing_and_methods(subjects):
    seed_orgs(subjects)
    send(subjects, "DELETE", "/api/core/org/domain", 401, json={})
    authenticate(subjects, "user")
    for body in [None, [], {}, {"org_name": "MainOrg"}, {"org_name": "", "domain_name": "x"}]:
        send(
            subjects,
            "DELETE",
            "/api/core/org/domain",
            400,
            content=__import__("json").dumps(body),
            headers={"Content-Type": "application/json"},
        )
    authenticate(subjects, "admin")
    for name in ["MainOrg", "missing"]:
        reply = send(subjects, "DELETE", "/api/core/org/domain", 500, json={"org_name": name, "domain_name": "absent"})[
            0
        ]
        assert reply.json()["error"]["code"] == "DOMAIN_DELETION_FAILED"
    send(subjects, "OPTIONS", "/api/core/org/domain", 200)
    send(subjects, "GET", "/api/core/org/domain", 405)
