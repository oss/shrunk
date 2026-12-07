"""Public organization link listing contract over HTTP."""

from datetime import datetime
from bson import ObjectId
import pytest
from tests.wire import BACKEND, isolated
from tests.wire import servers
from tests.sessions.test_identity_routes_http import send
from tests.organizations.test_org_routes import seed_orgs, ORG, OTHER
from tests.links.test_link_routes import seed_link, LINK
from tests.organizations.test_token_routes import seed_token, TOKEN, token_hash  # noqa: F401

PATH = f"/api/v1/organizations/{ORG}/links"


@pytest.fixture(scope="module")
def public_link_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("public-links-servers"),
    ) as pair:
        yield pair


@pytest.fixture
def subjects(public_link_servers):
    with isolated(public_link_servers) as pair:
        yield pair


def authorize(subjects, token_hash, **changes):
    owner = changes.pop("owner", {"type": "netid", "_id": "absent-owner"})
    if owner["type"] == "netid":
        subjects[1].users.update_one(
            {"netid": owner["_id"]}, {"$setOnInsert": {"roles": [{"role": "admin"}]}}, upsert=True
        )
    seed_token(
        subjects,
        token_hash,
        permissions=["read:links"],
        owner=owner,
        **changes,
    )
    return {"Authorization": "Bearer " + TOKEN}


@pytest.mark.parametrize("pixels", [False, True])
def test_public_org_links_stream_multiple_batches(subjects, token_hash, pixels):
    seed_orgs(subjects)
    _, db = subjects
    db.urls.insert_many(
        {
            "alias": f"batch-{index}",
            "owner": {"type": "org", "_id": ORG},
            "title": "Title",
            "long_url": "https://example.com",
            "timeCreated": datetime(2026, 1, 1),
            "is_tracking_pixel_link": pixels,
            "deleted": False,
        }
        for index in range(600)
    )
    seed_token(
        subjects,
        token_hash,
        owner={"type": "org", "_id": ORG},
        permissions=["read:tracking-pixels" if pixels else "read:links"],
    )
    path = f"/api/v1/tracking-pixels/{ORG}" if pixels else PATH
    reply = send(subjects, "GET", path, 200, headers={"Authorization": "Bearer " + TOKEN})[0]
    links = reply.json()["links"]
    assert len(links) == 600
    assert {link["alias"] for link in links} == {f"batch-{index}" for index in range(600)}
    assert all(link["is_tracking_pixel_link"] is pixels for link in links)


@pytest.mark.parametrize("kind", ["missing", "invalid", "permission", "revoked", "org", "other-org", "super"])
def test_org_links_authorization(subjects, token_hash, kind):
    seed_orgs(subjects)
    if kind == "missing":
        headers = {}
    elif kind == "invalid":
        headers = {"Authorization": "Bearer invalid"}
    else:
        changes = {}
        if kind == "permission":
            seed_token(subjects, token_hash, permissions=["read:organizations"])
            headers = {"Authorization": "Bearer " + TOKEN}
        else:
            if kind == "revoked":
                changes["deleted"] = True
            if kind in ("org", "other-org"):
                changes["owner"] = {"type": "org", "_id": ORG if kind == "org" else OTHER}
            headers = authorize(subjects, token_hash, **changes)
    status = 401 if kind in ("missing", "invalid", "revoked") else 403 if kind in ("permission", "other-org") else 200
    reply = send(subjects, "GET", PATH, status, headers=headers)[0]
    if status == 200:
        assert reply.json() == {"links": []}
    if kind == "other-org":
        assert reply.json()["error"]["code"] == "ORG_TOKEN_MISMATCH"


@pytest.mark.parametrize(
    "kind",
    [
        "ordinary",
        "pixel",
        "missing-flag",
        "deleted",
        "who",
        "other-owner",
        "expired",
        "deleted-org",
        "missing-org",
        "rich",
    ],
)
def test_org_links_filter_fields_and_read_only(subjects, token_hash, kind):
    seed_orgs(subjects)
    changes = {"owner": {"type": "org", "_id": ORG}, "is_tracking_pixel_link": False}
    if kind == "pixel":
        changes["is_tracking_pixel_link"] = True
    if kind == "deleted":
        changes["deleted"] = True
    if kind == "who":
        changes["alias"] = "who-hidden"
    if kind == "other-owner":
        changes["owner"] = {"type": "org", "_id": OTHER}
    if kind == "expired":
        changes["expiration_time"] = datetime(2000, 1, 1)
    if kind == "rich":
        changes.update(
            domain="custom.example",
            editors=[{"type": "netid", "_id": "EDITOR"}],
            viewers=[{"type": "org", "_id": OTHER}],
            deleted_by="old",
            deleted_time=datetime(2020, 1, 1),
        )
    seed_link(subjects, **changes)
    _client, db = subjects
    if kind == "missing-flag":
        db.urls.update_one({"_id": LINK}, {"$unset": {"is_tracking_pixel_link": ""}})
    if kind == "deleted-org":
        db.organizations.update_one({"_id": ORG}, {"$set": {"deleted": True}})
    if kind == "missing-org":
        db.organizations.delete_one({"_id": ORG})
    headers = authorize(subjects, token_hash)
    reply = send(subjects, "GET", PATH + "?unexpected=ignored", 404 if kind == "missing-org" else 200, headers=headers)[
        0
    ]
    if kind == "missing-org":
        assert reply.json()["error"]["code"] == "NO_SUCH_OBJECT"
    elif kind in ("pixel", "missing-flag", "deleted", "who", "other-owner"):
        assert reply.json() == {"links": []}
    else:
        row = reply.json()["links"][0]
        assert row["_id"] == str(LINK)
        assert row["owner"] == {"_id": str(ORG), "type": "org", "org_name": "MainOrg"}
        assert row["created_time"] == "2026-01-01T00:00:00+00:00"
        assert set(row) == {
            "_id",
            "title",
            "long_url",
            "owner",
            "created_time",
            "expiration_time",
            "domain",
            "alias",
            "deleted",
            "deletion_info",
            "editors",
            "viewers",
            "is_tracking_pixel_link",
        }
        assert row["deleted"] is False
    _client, db = subjects
    assert db.urls.count_documents({}) == 1
    assert db.visits.count_documents({}) == 0


def test_org_links_empty_missing_org_and_methods(subjects, token_hash):
    headers = authorize(subjects, token_hash)
    send(subjects, "GET", PATH, 200, {"links": []}, headers=headers)
    send(subjects, "GET", f"/api/v1/organizations/{ObjectId()}/links", 200, {"links": []}, headers=headers)
    send(subjects, "HEAD", PATH, 200, headers=headers)
    send(subjects, "HEAD", PATH, 401)
    send(subjects, "OPTIONS", PATH, 200)
    send(subjects, "POST", PATH, 405, headers=headers)
    send(subjects, "GET", PATH + "/", 404, headers=headers)
    send(subjects, "GET", "/api/v1/organizations/invalid/links", 404, headers=headers)
