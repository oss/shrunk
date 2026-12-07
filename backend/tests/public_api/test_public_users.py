"""Public user operations retain filtering, projection and permission contracts."""

from datetime import datetime
from bson import ObjectId
import pytest
from tests.wire import BACKEND, isolated
from tests.wire import servers
from tests.organizations.test_token_routes import token_hash, TOKEN, seed_token  # noqa: F401
from tests.sessions.test_identity_routes_http import send
from tests.organizations.test_org_routes import seed_orgs, ORG

PATH = "/api/v1/users"


@pytest.fixture(scope="module")
def public_user_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("public-user-servers"),
        SHRUNK_LDAP_URI="ldap://shrunk-e2e",
        SHRUNK_LDAP_QUERY_STR="uid={}",
        SHRUNK_LDAP_BASE_DN="dc=testing",
    ) as pair:
        yield pair


@pytest.fixture
def subjects(public_user_servers):
    with isolated(public_user_servers) as pair:
        yield pair


def seed_users(subjects):
    seed_orgs(subjects)
    roles = {
        "DEV_ADMIN": ["admin", "facstaff"],
        "DEV_FACSTAFF": ["facstaff"],
        "DEV_PWR_USER": ["power_user"],
        "DEV_WHITE": ["whitelisted"],
        "DEV_GUEST": ["guest"],
        "DEV_EMPTY": [],
    }
    _client, db = subjects
    db.users.insert_many(
        [{"netid": netid, "roles": [{"role": role} for role in values]} for netid, values in roles.items()]
    )
    db.organizations.update_one({"name": "OtherOrg"}, {"$set": {"guests": [{"netid": "DEV_FACSTAFF"}]}})
    db.urls.insert_many(
        [
            {
                "_id": ObjectId(f"66530000000000000000010{i}"),
                "owner": {"_id": "DEV_FACSTAFF", "type": "netid"},
                "alias": f"user-link-{i}",
                "long_url": "https://example.com",
                "title": "Title",
                "timeCreated": datetime(2026, 1, 1),
                "deleted": i == 1,
                "is_tracking_pixel_link": i == 2,
            }
            for i in range(3)
        ]
    )


@pytest.mark.parametrize("kind", ["missing", "invalid", "permission", "org", "super"])
def test_public_users_permissions(subjects, token_hash, kind):
    seed_users(subjects)
    seed_token(
        subjects,
        token_hash,
        permissions=["read:organizations"] if kind == "permission" else ["read:users"],
        owner={"type": "org", "_id": ORG} if kind == "org" else {"type": "netid", "_id": "DEV_ADMIN"},
    )
    headers = (
        {} if kind == "missing" else {"Authorization": "Bearer invalid" if kind == "invalid" else "Bearer " + TOKEN}
    )
    status = 401 if kind in ("missing", "invalid") else 403 if kind in ("permission", "org") else 200
    send(subjects, "GET", PATH + ("?unexpected=1" if kind != "super" else ""), status, headers=headers)


@pytest.mark.parametrize(
    ("query", "code"),
    [
        ("", None),
        ("?roles=admin", None),
        ("?roles=facstaff", None),
        ("?roles=power_user", None),
        ("?roles=whitelisted", None),
        ("?roles=admin,facstaff", None),
        ("?roles=%20admin%20,%20facstaff%20", None),
        ("?roles=admin,admin", None),
        ("?roles=facstaff&roles=admin", None),
        ("?filter=netid", None),
        ("?filter=roles", None),
        ("?filter=organizations,linksCreated", None),
        ("?filter=netid,roles", None),
        ("?filter=netid,netid", None),
        ("?filter=netid&filter=roles", None),
        ("?roles=admin&filter=netid", None),
        ("?roles=", "EMPTY_ROLES_PARAMETER"),
        ("?roles=&roles=admin", "EMPTY_ROLES_PARAMETER"),
        ("?roles=guest", "INVALID_ROLE"),
        ("?roles=Admin", "INVALID_ROLE"),
        ("?roles=admin,", "INVALID_ROLE"),
        ("?roles=bad&filter=", "INVALID_ROLE"),
        ("?filter=", "EMPTY_FILTER_PARAMETER"),
        ("?filter=bad", "INVALID_FIELD"),
        ("?filter=netid,", "INVALID_FIELD"),
        ("?unexpected=1", "INVALID_QUERY_PARAMETER"),
        ("?roles=admin&sort=netid", "INVALID_QUERY_PARAMETER"),
    ],
)
def test_public_users_query_contract(subjects, token_hash, query, code):
    seed_users(subjects)
    seed_token(subjects, token_hash, permissions=["read:users"], owner={"type": "netid", "_id": "DEV_ADMIN"})
    reply = send(subjects, "GET", PATH + query, 400 if code else 200, headers={"Authorization": "Bearer " + TOKEN})[0]
    if code:
        assert reply.json()["error"]["code"] == code
    elif not query:
        rows = reply.json()["users"]
        assert len(rows) == 6
        assert all(set(row) == {"netid", "roles", "linksCreated", "organizations"} for row in rows)
        faculty = next(row for row in rows if row["netid"] == "DEV_FACSTAFF")
        assert faculty["linksCreated"] == 3
        assert set(faculty["organizations"]) == {"MainOrg", "OtherOrg"}
    elif query in ("?filter=netid", "?filter=netid,netid", "?filter=netid&filter=roles"):
        assert all(set(row) == {"netid"} for row in reply.json()["users"])
    _client, db = subjects
    assert db.users.count_documents({}) == 6
    assert db.urls.count_documents({}) == 3


def test_public_users_empty_methods_and_ignored_body(subjects, token_hash):
    seed_token(subjects, token_hash, permissions=["read:users"], owner={"type": "netid", "_id": "DEV_ADMIN"})
    subjects[1].users.insert_one({"netid": "DEV_ADMIN", "roles": [{"role": "admin"}]})
    headers = {"Authorization": "Bearer " + TOKEN}
    send(subjects, "GET", PATH + "?roles=facstaff", 200, {"users": []}, headers=headers, content="{")
    send(subjects, "HEAD", PATH, 200, headers=headers)
    send(subjects, "HEAD", PATH, 401)
    send(subjects, "OPTIONS", PATH, 200)
    send(subjects, "POST", PATH, 405, headers=headers)
    send(subjects, "GET", PATH + "/", 404, headers=headers)


def test_public_users_return_all_batches(subjects, token_hash):
    seed_users(subjects)
    _, db = subjects
    db.users.insert_many({"netid": f"DEV_BATCH_{index}", "roles": []} for index in range(250))
    seed_token(subjects, token_hash, permissions=["read:users"], owner={"type": "netid", "_id": "DEV_ADMIN"})
    response = send(subjects, "GET", PATH, 200, headers={"Authorization": "Bearer " + TOKEN})[0]
    rows = response.json()["users"]
    assert len(rows) == 256
    assert {row["netid"] for row in rows if row["netid"].startswith("DEV_BATCH_")} == {
        f"DEV_BATCH_{index}" for index in range(250)
    }
