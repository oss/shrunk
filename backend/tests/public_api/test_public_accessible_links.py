"""Public user-accessible links characterize every existing access path."""

from datetime import datetime
import pytest
from tests.wire import BACKEND, isolated
from tests.wire import servers
from tests.organizations.test_token_routes import token_hash, TOKEN, seed_token  # noqa: F401
from tests.sessions.test_identity_routes_http import send
from tests.organizations.test_org_routes import seed_orgs, ORG, OTHER
from tests.links.test_link_routes import seed_link, LINK

PATH = "/api/v1/users/DEV_USER/links"


@pytest.fixture(scope="module")
def accessible_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("public-accessible-servers"),
        SHRUNK_LDAP_URI="ldap://shrunk-e2e",
        SHRUNK_LDAP_QUERY_STR="uid={}",
        SHRUNK_LDAP_BASE_DN="dc=testing",
    ) as pair:
        yield pair


@pytest.fixture
def subjects(accessible_servers):
    with isolated(accessible_servers) as pair:
        yield pair


@pytest.mark.parametrize(
    "kind",
    [
        "missing-token",
        "bad-token",
        "permission",
        "org-token",
        "owner",
        "owner-reversed",
        "owner-extra",
        "direct-editor",
        "direct-viewer",
        "org-owner",
        "org-editor",
        "org-viewer",
        "other-owner",
        "deleted-org",
        "hidden-org",
        "deleted-link",
        "pixel",
        "missing-flag",
        "expired",
        "who",
        "unknown-user",
        "directory-user",
        "missing-owner",
        "nullable",
    ],
)
def test_public_accessible_contract(subjects, token_hash, kind):
    seed_orgs(subjects)
    subjects[1].users.insert_one({"netid": "absent-owner", "roles": [{"role": "admin"}]})
    seed_token(
        subjects,
        token_hash,
        permissions=["read:users"] if kind == "permission" else ["read:links"],
        owner={"type": "org", "_id": ORG} if kind == "org-token" else {"type": "netid", "_id": "absent-owner"},
    )
    headers = (
        {}
        if kind == "missing-token"
        else {"Authorization": "Bearer invalid" if kind == "bad-token" else "Bearer " + TOKEN}
    )
    changes = {"owner": {"_id": "DEV_USER", "type": "netid"}, "is_tracking_pixel_link": False}
    if kind == "owner-reversed":
        changes["owner"] = {"type": "netid", "_id": "DEV_USER"}
    if kind == "owner-extra":
        changes["owner"]["note"] = "legacy metadata"
    if kind in ("direct-editor", "direct-viewer", "org-editor", "org-viewer", "other-owner"):
        changes["owner"] = {"_id": "DEV_OTHER", "type": "netid"}
    if kind in ("direct-editor", "direct-viewer"):
        changes["editors" if kind.endswith("editor") else "viewers"] = [{"_id": "DEV_USER", "type": "netid"}]
    if kind in ("org-editor", "org-viewer"):
        changes["editors" if kind.endswith("editor") else "viewers"] = [{"_id": ORG, "type": "org"}]
    if kind in ("org-owner", "deleted-org", "hidden-org", "missing-owner"):
        changes["owner"] = {"_id": ORG, "type": "org"}
    if kind == "missing-owner":
        changes["editors"] = [{"_id": "DEV_USER", "type": "netid"}]
    if kind == "deleted-link":
        changes["deleted"] = True
    if kind == "pixel":
        changes["is_tracking_pixel_link"] = True
    if kind == "expired":
        changes["expiration_time"] = datetime(2000, 1, 1)
    if kind == "who":
        changes["alias"] = "who-hidden"
    if kind == "nullable":
        changes.update(alias=None, title=None, long_url=None, timeCreated=None, editors=None, viewers=None)
    seed_link(subjects, **changes)
    _client, db = subjects
    if kind == "deleted-org":
        db.organizations.update_one({"_id": ORG}, {"$set": {"deleted": True}})
    if kind == "hidden-org":
        db.organizations.update_one({"_id": ORG}, {"$set": {"name": "who-hidden-main"}})
    if kind == "missing-owner":
        db.organizations.delete_one({"_id": ORG})
    if kind == "missing-flag":
        db.urls.update_one({"_id": LINK}, {"$unset": {"is_tracking_pixel_link": ""}})
    path = PATH.replace(
        "DEV_USER",
        "unknownuser" if kind == "unknown-user" else "directoryuser" if kind == "directory-user" else "DEV_USER",
    )
    status = (
        401
        if kind in ("missing-token", "bad-token")
        else 403
        if kind in ("permission", "org-token")
        else 400
        if kind == "unknown-user"
        else 404
        if kind == "missing-owner"
        else 200
    )
    reply = send(subjects, "GET", path + "?ignored=1", status, headers=headers)[0]
    if status == 200:
        rows = reply.json()["links"]
        excluded = kind in (
            "other-owner",
            "deleted-org",
            "hidden-org",
            "deleted-link",
            "pixel",
            "who",
            "directory-user",
        )
        assert len(rows) == (0 if excluded else 1)
        if rows:
            assert rows[0]["_id"] == str(LINK)
            assert "visits" not in rows[0]
            if kind == "nullable":
                assert rows[0]["alias"] is None
    _client, db = subjects
    assert db.urls.count_documents({}) == 1
    assert db.users.count_documents({}) == 1
    assert db.visits.count_documents({}) == 0


def test_public_accessible_empty_methods(subjects, token_hash):
    subjects[1].users.insert_one({"netid": "absent-owner", "roles": [{"role": "admin"}]})
    seed_token(subjects, token_hash, permissions=["read:links"], owner={"type": "netid", "_id": "absent-owner"})
    headers = {"Authorization": "Bearer " + TOKEN}
    send(subjects, "GET", PATH, 200, {"links": []}, headers=headers)
    send(subjects, "HEAD", PATH, 200, headers=headers)
    send(subjects, "HEAD", PATH, 401)
    send(subjects, "OPTIONS", PATH, 200)
    send(subjects, "POST", PATH, 405, headers=headers)
    send(subjects, "GET", PATH + "/", 404, headers=headers)


def test_public_accessible_links_streams_multiple_batches(subjects, token_hash):
    _, db = subjects
    db.users.insert_one({"netid": "DEV_ADMIN", "roles": [{"role": "admin"}]})
    seed_token(subjects, token_hash, permissions=["read:links"], owner={"type": "netid", "_id": "DEV_ADMIN"})
    db.urls.insert_many(
        {
            "owner": {"type": "netid", "_id": "DEV_USER"},
            "title": f"Link {i}",
            "long_url": "https://example.com",
            "timeCreated": datetime(2026, 1, 1),
            "alias": f"link-{i}",
            "deleted": False,
            "is_tracking_pixel_link": False,
        }
        for i in range(600)
    )
    rows = send(subjects, "GET", PATH, 200, headers={"Authorization": "Bearer " + TOKEN})[0].json()["links"]
    assert {row["title"] for row in rows} == {f"Link {i}" for i in range(600)}
