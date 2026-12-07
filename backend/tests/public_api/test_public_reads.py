"""Each public read is characterized before its native implementation is enabled."""

from datetime import datetime
from bson import ObjectId
import pytest
from tests.wire import BACKEND, isolated
from tests.wire import servers
from tests.organizations.test_token_routes import token_hash, TOKEN  # noqa: F401
from tests.sessions.test_identity_routes_http import send
from tests.organizations.test_org_routes import seed_orgs, ORG, OTHER
from tests.links.test_link_routes import seed_link, LINK

OPERATIONS = ["org-link", "legacy-org-link", "link", "pixel", "pixels"]


@pytest.fixture(scope="module")
def public_link_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("public-read-servers"),
    ) as pair:
        yield pair


def path(operation):
    return {
        "org-link": f"/api/v1/organizations/{ORG}/links/{LINK}",
        "legacy-org-link": f"/api/v1/links/{ORG}/{LINK}",
        "link": f"/api/v1/links/{LINK}",
        "pixel": f"/api/v1/tracking-pixels/{ORG}/{LINK}",
        "pixels": f"/api/v1/tracking-pixels/{ORG}",
    }[operation]


@pytest.fixture
def subjects(public_link_servers):
    with isolated(public_link_servers) as pair:
        yield pair


@pytest.mark.parametrize("operation", OPERATIONS)
@pytest.mark.parametrize(
    "kind",
    [
        "missing-auth",
        "bad-token",
        "permission",
        "org-token",
        "other-token",
        "super",
        "missing",
        "pixel",
        "legacy",
        "deleted",
        "expired",
        "who",
        "other-owner",
        "netid-owner",
        "missing-owner",
        "rich",
        "null-date",
        "null-fields",
    ],
)
def test_public_read_contract(subjects, token_hash, operation, kind):
    from tests.organizations.test_token_routes import seed_token

    seed_orgs(subjects)
    pixel = operation in ("pixel", "pixels")
    changes = {"owner": {"type": "org", "_id": ORG}, "is_tracking_pixel_link": pixel}
    if kind == "pixel":
        changes["is_tracking_pixel_link"] = not pixel
    if kind == "deleted":
        changes["deleted"] = True
    if kind == "null-fields":
        changes.update(
            title=None,
            long_url=None,
            timeCreated=None,
            deleted=None,
            editors=None,
            viewers=None,
            visits=None,
            unique_visits=None,
        )
    if kind == "null-date":
        changes["timeCreated"] = None
    if kind == "expired":
        changes["expiration_time"] = datetime(2000, 1, 1)
    if kind == "who":
        changes["alias"] = "who-hidden"
    if kind == "other-owner":
        changes["owner"] = {"type": "org", "_id": OTHER}
    if kind == "netid-owner":
        changes["owner"] = {"type": "netid", "_id": "DEV_USER"}
    if kind == "rich":
        changes.update(
            domain="custom.example",
            editors=[{"type": "netid", "_id": "EDITOR"}],
            viewers=[{"type": "org", "_id": OTHER}],
            deleted_by="old",
            deleted_time=datetime(2020, 1, 1),
        )
    if kind != "missing":
        seed_link(subjects, **changes)
    _client, db = subjects
    if kind == "legacy":
        db.urls.update_one({"_id": LINK}, {"$unset": {"is_tracking_pixel_link": ""}})
    if kind == "missing-owner":
        db.organizations.delete_one({"_id": ORG})
    if kind not in ("org-token", "other-token"):
        db.users.insert_one({"netid": "absent-owner", "roles": [{"role": "admin"}]})
    permission = "read:tracking-pixels" if pixel else "read:links"
    seed_token(
        subjects,
        token_hash,
        permissions=["read:users"] if kind == "permission" else [permission],
        owner={"type": "org", "_id": OTHER if kind == "other-token" else ORG}
        if kind in ("org-token", "other-token")
        else {"type": "netid", "_id": "absent-owner"},
    )
    headers = (
        {}
        if kind == "missing-auth"
        else {"Authorization": "Bearer invalid" if kind == "bad-token" else "Bearer " + TOKEN}
    )
    if kind in ("missing-auth", "bad-token"):
        status = 401
    elif kind in ("permission", "other-token") or (operation == "link" and kind == "org-token"):
        status = 403
    elif operation == "pixels":
        status = 404 if kind == "missing-owner" else 200
    elif kind in ("missing", "pixel") or (pixel and kind == "legacy"):
        status = 404
    elif kind in ("other-owner", "netid-owner") and operation != "link":
        status = 403
    elif kind == "missing-owner":
        status = 404
    else:
        status = 200
    reply = send(subjects, "GET", path(operation), status, headers=headers)[0]
    if status == 200:
        if operation == "pixels":
            rows = reply.json()["links"]
            assert len(rows) == (
                0
                if kind in ("missing", "pixel", "legacy", "deleted", "who", "other-owner", "netid-owner", "null-fields")
                else 1
            )
        else:
            row = reply.json()
            assert row["_id"] == str(LINK)
            assert row["created_time"] == (
                None if kind in ("null-date", "null-fields") else "2026-01-01T00:00:00+00:00"
            )
            assert row["is_tracking_pixel_link"] is pixel
            assert row["deleted"] is (None if kind == "null-fields" else kind == "deleted")
            assert ("visits" in row) is (operation == "link")
    _client, db = subjects
    assert db.visits.count_documents({}) == 0
    assert db.urls.count_documents({}) == (0 if kind == "missing" else 1)


@pytest.mark.parametrize("operation", OPERATIONS)
def test_public_read_methods(subjects, token_hash, operation):
    permission = "read:tracking-pixels" if operation in ("pixel", "pixels") else "read:links"
    from tests.organizations.test_token_routes import seed_token

    seed_token(subjects, token_hash, permissions=[permission], owner={"type": "netid", "_id": "absent-owner"})
    subjects[1].users.insert_one({"netid": "absent-owner", "roles": [{"role": "admin"}]})
    headers = {"Authorization": "Bearer " + TOKEN}
    seed_orgs(subjects)
    seed_link(subjects, owner={"type": "org", "_id": ORG}, is_tracking_pixel_link=operation in ("pixel", "pixels"))
    send(subjects, "HEAD", path(operation), 200, headers=headers)
    send(subjects, "OPTIONS", path(operation), 200)
    send(subjects, "DELETE", path(operation), 405, headers=headers)
    send(subjects, "GET", path(operation) + "/", 404, headers=headers)
