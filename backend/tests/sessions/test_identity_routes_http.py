"""One-operation-at-a-time identity HTTP contracts."""

from datetime import datetime
import base64
from bson import ObjectId

import pytest

from tests.wire import BACKEND, isolated
from tests.sessions.test_user_info_http import login
from tests.wire import servers


@pytest.fixture(scope="module")
def identity_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("identity-routes"),
    ) as subjects:
        yield subjects


@pytest.fixture
def subjects(identity_servers):
    with isolated(identity_servers) as subjects:
        yield subjects


def send(subjects, method, path, status, expected=None, dynamic_fields=(), expected_cookie=None, **kwargs):
    headers = {"X-Request-ID": "identity-route-parity", **kwargs.pop("headers", {})}
    responses = [subjects[0].request(method, path, headers=headers, **kwargs)]
    for response in responses:
        assert response.status_code == status, response.text
        assert response.headers["x-request-id"] == "identity-route-parity"
        if expected_cookie is None:
            assert "set-cookie" not in response.headers
        else:
            assert response.headers["set-cookie"] == expected_cookie
        if expected is not None:
            assert response.json() == expected
        if dynamic_fields:
            payload = response.json()
            for key in dynamic_fields:
                assert isinstance(payload[key], str)
    return responses


def authenticate(subjects, actor):
    if actor:
        login(subjects, "user" if actor == "blacklisted" else actor)
        if actor == "blacklisted":
            _client, db = subjects
            db.users.update_one({"netid": "DEV_USER"}, {"$push": {"roles": {"role": "blacklisted"}}})


def seed_target(subjects, roles=("facstaff", "power_user")):
    _client, db = subjects
    db.users.replace_one(
        {"netid": "DEV_TARGET"},
        {
            "_id": ObjectId("665200000000000000000010"),
            "netid": "DEV_TARGET",
            "date_created": datetime(2026, 1, 1),
            "roles": [
                {"role": role, "granted_by": "manual", "comment": "keep", "time_granted": datetime(2026, 1, 1)}
                for role in roles
            ],
        },
        upsert=True,
    )


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_create_user_permissions(subjects, actor):
    authenticate(subjects, actor)
    status = 401 if actor is None else 204 if actor == "admin" else 403
    send(subjects, "POST", "/api/core/user", status, json={"netid": "DEV_NEW", "roles": ["facstaff"]})
    _client, db = subjects
    user = db.users.find_one({"netid": "DEV_NEW"})
    if status == 204:
        assert [role["role"] for role in user["roles"]] == ["facstaff"]
        assert user["roles"][0]["granted_by"] == "DEV_ADMIN"
        assert user["roles"][0]["comment"] == ""
        assert isinstance(user["date_created"], datetime)
        assert isinstance(user["roles"][0]["time_granted"], datetime)
    else:
        assert user is None


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"netid": "unknown"},
        {"netid": 1},
        {"netid": "DEV_NEW", "roles": ["invalid"]},
        {"netid": "DEV_NEW", "roles": [1]},
        {"netid": "DEV_NEW", "roles": None},
    ],
)
def test_create_user_validation(subjects, body):
    login(subjects, "admin")
    send(subjects, "POST", "/api/core/user", 400, json=body)
    _client, db = subjects
    assert db.users.count_documents({"netid": "DEV_NEW"}) == 0


def test_create_user_duplicate_defaults_and_methods(subjects):
    login(subjects, "admin")
    send(subjects, "POST", "/api/core/user", 204, json={"netid": "DEV_NEW", "comment": "ignored"})
    _client, db = subjects
    assert db.users.find_one({"netid": "DEV_NEW"})["roles"] == []
    send(subjects, "POST", "/api/core/user", 400, json={"netid": "DEV_NEW"})
    send(subjects, "POST", "/api/core/user", 204, json={"netid": "DEV_SECOND", "roles": "facstaff"})
    for value in ("null", "[]", '"string"', "{"):
        send(subjects, "POST", "/api/core/user", 400, content=value, headers={"Content-Type": "application/json"})
    send(subjects, "POST", "/api/core/user", 415, content="plain")
    send(subjects, "OPTIONS", "/api/core/user", 200)
    send(subjects, "GET", "/api/core/user", 405)
    send(subjects, "POST", "/api/core/user/", 404, json={"netid": "DEV_OTHER"})


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_delete_user_permissions(subjects, actor):
    seed_target(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 204 if actor == "admin" else 403
    send(subjects, "DELETE", "/api/core/user", status, json={"netid": "DEV_TARGET"})
    _client, db = subjects
    assert (db.users.find_one({"netid": "DEV_TARGET"}) is None) == (status == 204)


def test_delete_user_missing_validation_and_self(subjects):
    authenticate(subjects, "admin")
    send(subjects, "DELETE", "/api/core/user", 404, json={"netid": "DEV_MISSING"})
    for body in ({}, {"netid": ""}, {"netid": None}, {"netid": 1}):
        send(subjects, "DELETE", "/api/core/user", 400, json=body)
    send(subjects, "DELETE", "/api/core/user", 400, content="null", headers={"Content-Type": "application/json"})
    send(subjects, "DELETE", "/api/core/user", 415, content="plain")
    send(subjects, "DELETE", "/api/core/user", 204, json={"netid": "DEV_ADMIN"})
    client, _db = subjects
    assert client.get("/api/core/user/info").json()["privileges"] == []
    assert not client.cookies.get("shrunk_session")
    send(subjects, "OPTIONS", "/api/core/user", 200)
    send(subjects, "GET", "/api/core/user", 405)


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_grant_user_role_permissions(subjects, actor):
    seed_target(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 204 if actor == "admin" else 403
    send(
        subjects,
        "PATCH",
        "/api/core/user/roles",
        status,
        json={"netid": "DEV_TARGET", "role": "whitelisted", "comment": "test"},
    )
    _client, db = subjects
    assert ("whitelisted" in [role["role"] for role in db.users.find_one({"netid": "DEV_TARGET"})["roles"]]) == (
        status == 204
    )


@pytest.mark.parametrize(
    ("target", "role", "status"),
    [
        ("DEV_TARGET", "facstaff", 403),
        ("DEV_TARGET", "power_user", 403),
        ("DEV_TARGET", "admin", 204),
        ("DEV_TARGET", "guest", 204),
        ("DEV_TARGET", "invalid", 403),
        ("DEV_TARGET", "", 400),
        ("DEV_MISSING", "whitelisted", 400),
        ("invalid", "whitelisted", 400),
    ],
)
def test_grant_user_role_validation(subjects, target, role, status):
    seed_target(subjects)
    authenticate(subjects, "admin")
    send(subjects, "PATCH", "/api/core/user/roles", status, json={"netid": target, "role": role, "comment": "test"})
    if status == 204:
        _client, db = subjects
        granted = next(entry for entry in db.users.find_one({"netid": target})["roles"] if entry["role"] == role)
        assert granted["granted_by"] == "DEV_ADMIN"
        assert granted["comment"] == "test"
        assert isinstance(granted["time_granted"], datetime)
        send(subjects, "PATCH", "/api/core/user/roles", 403, json={"netid": target, "role": role})


def seed_blacklist_links(subjects):
    _client, db = subjects
    db.urls.insert_many(
        [
            {
                "_id": ObjectId("665200000000000000000020"),
                "owner": {"type": "netid", "_id": "DEV_TARGET"},
                "deleted": False,
            },
            {
                "_id": ObjectId("665200000000000000000021"),
                "owner": {"type": "netid", "_id": "DEV_TARGET"},
                "deleted": True,
                "deleted_by": "manual",
            },
            {
                "_id": ObjectId("665200000000000000000022"),
                "owner": {"type": "netid", "_id": "DEV_OTHER"},
                "deleted": False,
            },
            {
                "_id": ObjectId("665200000000000000000023"),
                "owner": {"type": "org", "_id": ObjectId("665200000000000000000030")},
                "deleted": False,
            },
            {"_id": ObjectId("665200000000000000000024"), "owner": {"type": "netid", "_id": "DEV_TARGET"}},
        ]
    )


def test_grant_user_role_blacklist_side_effects(subjects):
    seed_target(subjects)
    seed_blacklist_links(subjects)
    authenticate(subjects, "admin")
    send(subjects, "PATCH", "/api/core/user/roles", 204, json={"netid": "DEV_TARGET", "role": "blacklisted"})
    _client, db = subjects
    for suffix in ("20", "24"):
        link = db.urls.find_one({"_id": ObjectId("6652000000000000000000" + suffix)})
        assert link["deleted"] is True
        assert link["deleted_by"] == "!BLACKLISTED"
        assert isinstance(link["deleted_time"], datetime)
    assert db.urls.find_one({"_id": ObjectId("665200000000000000000021")})["deleted_by"] == "manual"
    assert db.urls.find_one({"_id": ObjectId("665200000000000000000022")})["deleted"] is False
    assert db.urls.find_one({"_id": ObjectId("665200000000000000000023")})["deleted"] is False
    for body in ({}, {"netid": "DEV_TARGET"}, {"netid": "DEV_TARGET", "role": None}):
        send(subjects, "PATCH", "/api/core/user/roles", 400, json=body)
    send(subjects, "PATCH", "/api/core/user/roles", 400, content="null", headers={"Content-Type": "application/json"})
    send(subjects, "OPTIONS", "/api/core/user/roles", 200)
    send(subjects, "POST", "/api/core/user/roles", 405)


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_revoke_user_role_permissions(subjects, actor):
    seed_target(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 204 if actor == "admin" else 403
    send(subjects, "DELETE", "/api/core/user/roles", status, json={"netid": "DEV_TARGET", "role": "power_user"})
    _client, db = subjects
    assert ("power_user" not in [role["role"] for role in db.users.find_one({"netid": "DEV_TARGET"})["roles"]]) == (
        status == 204
    )


@pytest.mark.parametrize(
    ("target", "role", "status"),
    [
        ("DEV_TARGET", "facstaff", 204),
        ("DEV_TARGET", "power_user", 204),
        ("DEV_TARGET", "admin", 403),
        ("DEV_TARGET", "guest", 403),
        ("DEV_TARGET", "invalid", 403),
        ("DEV_TARGET", "", 400),
        ("DEV_MISSING", "whitelisted", 404),
        ("invalid", "whitelisted", 404),
    ],
)
def test_revoke_user_role_validation(subjects, target, role, status):
    seed_target(subjects)
    authenticate(subjects, "admin")
    send(subjects, "DELETE", "/api/core/user/roles", status, json={"netid": target, "role": role})
    if status == 204:
        send(subjects, "DELETE", "/api/core/user/roles", 403, json={"netid": target, "role": role})


def test_revoke_user_role_blacklist_side_effects(subjects):
    seed_target(subjects, ("facstaff", "power_user", "blacklisted"))
    seed_blacklist_links(subjects)
    _client, db = subjects
    db.urls.update_many(
        {"owner._id": "DEV_TARGET", "deleted": {"$ne": True}},
        {"$set": {"deleted": True, "deleted_by": "!BLACKLISTED", "deleted_time": datetime(2026, 1, 1)}},
    )
    db.urls.update_one(
        {"_id": ObjectId("665200000000000000000022")},
        {"$set": {"deleted": True, "deleted_by": "!BLACKLISTED", "deleted_time": datetime(2026, 1, 1)}},
    )
    authenticate(subjects, "admin")
    send(subjects, "DELETE", "/api/core/user/roles", 204, json={"netid": "DEV_TARGET", "role": "blacklisted"})
    _client, db = subjects
    assert [role["role"] for role in db.users.find_one({"netid": "DEV_TARGET"})["roles"]] == [
        "facstaff",
        "power_user",
    ]
    for suffix in ("20", "24"):
        link = db.urls.find_one({"_id": ObjectId("6652000000000000000000" + suffix)})
        assert link["deleted"] is False
        assert "deleted_by" not in link
        assert "deleted_time" not in link
    assert db.urls.find_one({"_id": ObjectId("665200000000000000000021")})["deleted_by"] == "manual"
    assert db.urls.find_one({"_id": ObjectId("665200000000000000000022")})["deleted"] is True
    send(subjects, "DELETE", "/api/core/user/roles", 400, json={})
    send(subjects, "DELETE", "/api/core/user/roles", 400, content="null", headers={"Content-Type": "application/json"})
    send(subjects, "DELETE", "/api/core/user/roles", 415, content="plain")
    send(subjects, "OPTIONS", "/api/core/user/roles", 200)


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_all_users_permissions(subjects, actor):
    seed_target(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 200 if actor == "admin" else 403
    responses = send(subjects, "POST", "/api/core/user/all", status, json={})
    if status == 200:
        assert len(responses[0].json()["users"]) == 2


def test_all_users_includes_multiple_batches(subjects):
    _client, db = subjects
    db.users.insert_many({"netid": f"DEV_LIST_{i}", "roles": []} for i in range(250))
    authenticate(subjects, "admin")
    users = send(subjects, "POST", "/api/core/user/all", 200, json={})[0].json()["users"]
    assert {user["netid"] for user in users} == {"DEV_ADMIN", *(f"DEV_LIST_{i}" for i in range(250))}


def seed_user_listing(subjects):
    seed_target(subjects)
    _client, db = subjects
    db.users.insert_one(
        {
            "_id": ObjectId("665200000000000000000011"),
            "netid": "OTHER",
            "date_created": datetime(2026, 1, 1),
            "roles": [{"role": "guest"}],
        }
    )
    db.organizations.insert_many(
        [
            {"name": "AlphaOrg", "members": [{"netid": "DEV_TARGET", "role": "member"}], "guests": []},
            {"name": "LegacyGuestOrg", "members": [], "guests": [{"netid": "DEV_TARGET"}]},
        ]
    )
    db.urls.insert_many(
        [
            {"owner": {"type": "netid", "_id": "DEV_TARGET"}, "deleted": False},
            {"owner": {"type": "netid", "_id": "DEV_TARGET"}, "deleted": True},
            {"owner": {"type": "netid", "_id": "DEV_TARGET"}, "is_tracking_pixel_link": True},
            {"owner": {"type": "netid", "_id": "OTHER"}},
        ]
    )


@pytest.mark.parametrize(
    ("operations", "netids"),
    [
        ([], ["DEV_ADMIN", "DEV_TARGET", "OTHER"]),
        (
            [{"type": "filter", "field": "netid", "specification": "matches", "filterString": "DEV_TARGET"}],
            ["DEV_TARGET"],
        ),
        (
            [{"type": "filter", "field": "roles", "specification": "contains", "filterString": " power_user , guest "}],
            ["DEV_TARGET", "OTHER"],
        ),
        (
            [{"type": "filter", "field": "organizations", "specification": "contains", "filterString": "AlphaOrg"}],
            ["DEV_TARGET"],
        ),
        (
            [
                {
                    "type": "filter",
                    "field": "organizations",
                    "specification": "contains",
                    "filterString": "LegacyGuestOrg",
                }
            ],
            ["DEV_TARGET"],
        ),
        ([{"type": "filter", "field": "linksCreated", "specification": "gt", "filterString": "2"}], ["DEV_TARGET"]),
        (
            [{"type": "filter", "field": "linksCreated", "specification": "lt", "filterString": "2"}],
            ["DEV_ADMIN", "OTHER"],
        ),
        ([{"type": "sort", "field": "netid", "specification": "asc"}], ["DEV_ADMIN", "DEV_TARGET", "OTHER"]),
        ([{"type": "sort", "field": "netid", "specification": "desc"}], ["OTHER", "DEV_TARGET", "DEV_ADMIN"]),
    ],
)
def test_all_users_operations(subjects, operations, netids):
    seed_user_listing(subjects)
    authenticate(subjects, "admin")
    responses = send(subjects, "POST", "/api/core/user/all", 200, json={"operations": operations})
    users = responses[0].json()["users"]
    assert [user["netid"] for user in users] == netids
    target = next((user for user in users if user["netid"] == "DEV_TARGET"), None)
    if target:
        assert target["linksCreated"] == 3
        assert target["roles"] == ["facstaff", "power_user"]
        assert target["organizations"] == ["AlphaOrg", "LegacyGuestOrg"]


def test_all_users_validation_and_methods(subjects):
    authenticate(subjects, "admin")
    for body in (
        {"operations": None},
        {"operations": [1]},
        {"operations": [{"type": "filter", "field": "linksCreated", "specification": "gt", "filterString": "invalid"}]},
    ):
        send(subjects, "POST", "/api/core/user/all", 400, json=body)
    send(subjects, "POST", "/api/core/user/all", 400, content="null", headers={"Content-Type": "application/json"})
    send(subjects, "POST", "/api/core/user/all", 415, content="plain")
    send(subjects, "OPTIONS", "/api/core/user/all", 200)
    send(subjects, "DELETE", "/api/core/user/all", 405)


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_user_options_permissions(subjects, actor):
    authenticate(subjects, actor)
    status = 401 if actor is None else 200 if actor == "admin" else 403
    responses = send(subjects, "GET", "/api/core/user/options", status)
    if status == 200:
        options = responses[0].json()["options"]
        assert options["TYPE_OPTIONS"] == ["filter", "sort"]
        assert options["FIELD_OPTIONS"] == ["netid", "organizations", "roles", "linksCreated"]
        assert options["INTERNAL_TO_EXTERNAL"]["linksCreated"] == "Links Created"
        assert len(options) == 12


def test_user_options_methods(subjects):
    send(subjects, "OPTIONS", "/api/core/user/options", 200)
    send(subjects, "POST", "/api/core/user/options", 405)
    authenticate(subjects, "admin")
    send(subjects, "HEAD", "/api/core/user/options", 200)
    send(subjects, "GET", "/api/core/user/options/", 404)


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_user_valid_permissions(subjects, actor):
    authenticate(subjects, actor)
    path = "/api/core/user/" + base64.b32encode(b"DEV_NEW").decode() + "/valid"
    send(
        subjects,
        "GET",
        path,
        401 if actor is None else 403 if actor == "blacklisted" else 200,
        {"valid": True} if actor and actor != "blacklisted" else None,
    )


@pytest.mark.parametrize(
    ("entity", "valid"), [("DEV_NEW", True), ("missing", False), ("bad/netid", False), ("existing", True)]
)
def test_user_valid_entities(subjects, entity, valid):
    authenticate(subjects, "user")
    _client, db = subjects
    db.users.insert_one({"netid": "existing", "roles": []})
    path = "/api/core/user/" + base64.b32encode(entity.encode()).decode() + "/valid"
    send(subjects, "GET", path, 200, {"valid": valid})
    send(subjects, "HEAD", path, 200)
    send(subjects, "OPTIONS", path, 200)
    send(subjects, "POST", path, 405)


@pytest.mark.parametrize("encoded", ["BAD!", "74======", "bad", "DEV_NEW"])
def test_user_valid_bad_encoding(subjects, encoded):
    path = f"/api/core/user/{encoded}/valid"
    for method in ["GET", "HEAD", "OPTIONS", "POST"]:
        send(subjects, method, path, 405 if method == "POST" else 404)


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_position_permissions(subjects, actor):
    authenticate(subjects, actor)
    path = "/api/core/user/" + base64.b32encode(b"missing").decode() + "/position"
    status = 401 if actor is None else 200 if actor == "admin" else 403
    responses = send(subjects, "GET", path, status)
    if status == 200:
        assert responses[0].json() == {
            key: ["LDAP queries disabled"] for key in ["titles", "departments", "employmentTypes"]
        }


@pytest.fixture(scope="module")
def directory_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("directory-routes"),
        SHRUNK_LDAP_URI="ldap://shrunk-e2e",
        SHRUNK_LDAP_QUERY_STR="uid={}",
    ) as pair:
        yield pair


@pytest.mark.parametrize(
    ("entity", "expected"),
    [
        ("directoryuser", {"titles": ["Professor"], "departments": ["Computer Science"], "employmentTypes": ["STAFF"]}),
        (
            "directoryguest",
            {"titles": ["No titles found"], "departments": ["No departments found"], "employmentTypes": ["GUEST"]},
        ),
        ("missing", {key: ["LDAP queries disabled"] for key in ["titles", "departments", "employmentTypes"]}),
        ("serverdown", {key: ["LDAP queries disabled"] for key in ["titles", "departments", "employmentTypes"]}),
    ],
)
def test_position_directory(directory_servers, entity, expected):
    with isolated(directory_servers) as subjects:
        authenticate(subjects, "admin")
        encoded = base64.b32encode(entity.encode()).decode()
        path = f"/api/core/user/{encoded}/position"
        send(subjects, "GET", path, 200, expected)
        send(subjects, "HEAD", path, 200)
        send(subjects, "OPTIONS", path, 200)
        send(subjects, "POST", path, 405)
        send(
            subjects,
            "GET",
            f"/api/core/user/{encoded}/valid",
            200,
            {"valid": entity in ["directoryuser", "directoryguest"]},
        )


def test_position_bad_encoding(subjects):
    for method in ["GET", "HEAD", "OPTIONS", "POST"]:
        send(subjects, method, "/api/core/user/74======/position", 405 if method == "POST" else 404)


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_get_user_permissions(subjects, actor):
    authenticate(subjects, actor)
    seed_target(subjects)
    status = 401 if actor is None else 200 if actor == "admin" else 403
    responses = send(subjects, "GET", "/api/core/user/DEV_TARGET", status)
    if status == 200:
        assert responses[0].json() == {
            "netid": "DEV_TARGET",
            "date_created": "2026-01-01T00:00:00+00:00",
            "roles": ["facstaff", "power_user"],
            "linksCreated": 0,
            "organizations": [],
        }


def test_get_user_counts_missing_and_methods(subjects):
    authenticate(subjects, "admin")
    seed_user_listing(subjects)
    response = send(subjects, "GET", "/api/core/user/DEV_TARGET", 200)[0]
    assert response.json()["linksCreated"] == 3
    assert response.json()["organizations"] == ["AlphaOrg"]
    send(subjects, "GET", "/api/core/user/DEV_MISSING", 404)
    send(subjects, "GET", "/api/core/user/missing", 400)
    send(subjects, "HEAD", "/api/core/user/DEV_TARGET", 200)
    send(subjects, "OPTIONS", "/api/core/user/DEV_TARGET", 200)
    send(subjects, "POST", "/api/core/user/DEV_TARGET", 405)
    send(subjects, "GET", "/api/core/user/DEV_TARGET/", 404)
    for name in ["all", "roles"]:
        send(subjects, "GET", f"/api/core/user/{name}", 400)


def test_get_user_directory_only(directory_servers):
    with isolated(directory_servers) as subjects:
        authenticate(subjects, "admin")
        send(subjects, "GET", "/api/core/user/directoryuser", 404)
        send(subjects, "GET", "/api/core/user/missing", 400)
