"""Public link creation HTTP contracts."""

import json
from bson import ObjectId
import pytest
from tests.wire import BACKEND, isolated
from tests.wire import servers
from tests.public_api.test_public_creations import create_reply
from tests.organizations.test_token_routes import token_hash, TOKEN, seed_token  # noqa: F401
from tests.sessions.test_identity_routes_http import authenticate, send
from tests.organizations.test_org_routes import seed_orgs, ORG, OTHER
from tests.links.test_link_routes import seed_link, LINK


@pytest.fixture(scope="module")
def public_creation_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("public-link-create-servers"),
        SHRUNK_LDAP_URI="ldap://shrunk-e2e",
        SHRUNK_LDAP_QUERY_STR="uid={}",
        SHRUNK_LDAP_BASE_DN="dc=testing",
        SHRUNK_PUBLIC_ORIGIN="http://public.example",
    ) as pair:
        yield pair


@pytest.fixture
def subjects(public_creation_servers):
    with isolated(public_creation_servers) as pair:
        yield pair


@pytest.mark.parametrize("destination", ["ftp://example.com/file", "http://127.0.0.1/", "http://169.254.169.254/"])
def test_destination_policy_applies_to_core_create_edit_and_public_create(subjects, token_hash, destination):
    seed_orgs(subjects)
    seed_link(subjects, owner={"type": "netid", "_id": "DEV_FACSTAFF"})
    seed_token(subjects, token_hash, permissions=["create:links"], owner={"type": "org", "_id": ORG})
    authenticate(subjects, "facstaff")
    client, db = subjects
    original = db.urls.find_one({"_id": LINK})
    assert client.post("/api/core/link", json={"long_url": destination}).status_code == 403
    assert client.patch(f"/api/core/link/{LINK}", json={"long_url": destination}).status_code == 400
    assert (
        client.post(
            "/api/v1/links", headers={"Authorization": "Bearer " + TOKEN}, json={"long_url": destination}
        ).status_code
        == 400
    )
    assert db.urls.find_one({"_id": LINK}) == original
    assert db.urls.count_documents({}) == 1


@pytest.mark.parametrize(
    "kind",
    [
        "missing-token",
        "bad-token",
        "permission",
        "super-org",
        "super-netid",
        "org-default",
        "org-explicit",
        "org-spaces",
        "org-mismatch",
        "org-netid",
        "conflict",
        "missing-owner",
        "missing-url",
        "invalid-org",
        "unknown-org",
        "unknown-netid",
        "bad-url",
        "uppercase-alias",
        "bad-alias",
        "duplicate-alias",
        "generated",
        "expiration",
        "unicode-title",
        "unsafe",
        "pending",
        "denied",
        "approved",
        "blocked",
        "check-existing",
        "check-other-owner",
        "check-pixel",
        "check-deleted",
    ],
)
def test_public_link_creation(subjects, token_hash, kind):
    seed_orgs(subjects)
    if kind == "org-spaces":
        _client, db = subjects
        db.organizations.update_one({"_id": ORG}, {"$set": {"name": " "}})
    org_token = kind.startswith("org-")
    seed_token(
        subjects,
        token_hash,
        permissions=["read:links"] if kind == "permission" else ["create:links"],
        owner={"type": "org", "_id": ORG} if org_token else {"type": "netid", "_id": "absent-owner"},
    )
    if not org_token:
        subjects[1].users.insert_one({"netid": "absent-owner", "roles": [{"role": "admin"}]})
    headers = (
        {}
        if kind == "missing-token"
        else {"Authorization": "Bearer invalid" if kind == "bad-token" else "Bearer " + TOKEN}
    )
    body = {"organization_id": str(ORG), "long_url": "https://example.com/path", "alias": "publicalias"}
    if kind in ("super-netid", "org-netid", "unknown-netid", "check-existing", "check-other-owner"):
        body.pop("organization_id")
        body["owner_netid"] = (
            "unknownuser" if kind == "unknown-netid" else "DEV_OTHER" if kind == "check-other-owner" else "DEV_OWNER"
        )
    if kind in ("org-default", "missing-owner"):
        body.pop("organization_id")
    if kind == "org-mismatch":
        body["organization_id"] = str(OTHER)
    if kind == "conflict":
        body["owner_netid"] = "DEV_OWNER"
    if kind == "missing-url":
        body.pop("long_url")
    if kind == "invalid-org":
        body["organization_id"] = "g" * 24
    if kind == "unknown-org":
        body["organization_id"] = str(ObjectId("665300000000000000009999"))
    if kind == "bad-url":
        body["long_url"] = "not a url"
    if kind == "uppercase-alias":
        body["alias"] = "PUBLIC_ALIAS"
    if kind == "bad-alias":
        body["alias"] = "a!bcd"
    if kind == "generated":
        body.pop("alias")
    if kind == "expiration":
        body["expiration_time"] = "2028-01-02T03:04:05+02:00"
    if kind == "unicode-title":
        body["title"] = "Link ☃"
    if kind in ("unsafe", "pending", "denied", "approved"):
        body["long_url"] = "https://malware.testing.google.test/path"
    if kind == "blocked":
        body["long_url"] = "https://blocked.example/path"
    if kind.startswith("check-"):
        body["check_existing"] = True
        seed_link(
            subjects,
            owner={"type": "netid", "_id": "DEV_OWNER"}
            if kind in ("check-existing", "check-other-owner")
            else {"type": "org", "_id": ORG},
            is_tracking_pixel_link=kind == "check-pixel",
            deleted=kind == "check-deleted",
        )
    if kind == "duplicate-alias":
        seed_link(subjects, alias="MainOrg-publicalias", is_tracking_pixel_link=False)
    _client, db = subjects
    if kind in ("pending", "denied", "approved"):
        db.unsafe_links.insert_one({"long_url": body["long_url"], "status": kind})
    if kind == "blocked":
        db.grants.insert_one({"entity": "blocked.example", "role": "blocked_url"})
    status = (
        401
        if kind in ("missing-token", "bad-token")
        else 403
        if kind in ("permission", "org-mismatch", "org-netid", "unsafe", "pending", "denied")
        else 400
        if kind
        in (
            "conflict",
            "missing-owner",
            "missing-url",
            "invalid-org",
            "unknown-org",
            "unknown-netid",
            "bad-url",
            "bad-alias",
            "duplicate-alias",
            "blocked",
        )
        else 201
    )
    if kind == "check-existing":
        reply = send(
            subjects, "POST", "/api/v1/links", 201, {"id": str(LINK), "alias": "link-alias"}, json=body, headers=headers
        )[0]
        assert "link" not in reply.json()
    elif status == 201:
        owner = {"type": "netid", "_id": body["owner_netid"]} if "owner_netid" in body else {"type": "org", "_id": ORG}
        create_reply(
            subjects,
            "/api/v1/links",
            body,
            headers,
            "urls",
            expected_owner=owner,
            prefix="" if kind == "org-spaces" else "who" if "owner_netid" in body else "MainOrg",
        )
    else:
        send(subjects, "POST", "/api/v1/links", status, json=body, headers=headers)
    _client, db = subjects
    existing = int(kind.startswith("check-") or kind == "duplicate-alias")
    assert db.urls.count_documents({}) == existing + int(status == 201 and kind != "check-existing")
    assert db.unsafe_links.count_documents({}) == int(kind in ("unsafe", "pending", "denied", "approved"))
    assert db.users.count_documents({}) == int(not org_token)


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        {"extra": 1},
        {"title": ""},
        {"long_url": ""},
        {"alias": "tiny"},
        {"expiration_time": "not-time"},
        {"organization_id": "short"},
        {"owner_netid": 1},
        {"check_existing": "yes"},
    ],
)
def test_public_link_creation_schema_before_auth(subjects, body):
    reply = send(
        subjects, "POST", "/api/v1/links", 400, content=json.dumps(body), headers={"Content-Type": "application/json"}
    )[0]
    assert reply.headers["content-type"].startswith("text/html")


def test_public_link_creation_media_and_methods(subjects):
    send(subjects, "POST", "/api/v1/links", 400, content="{}", headers={"Content-Type": "text/plain"})
    send(subjects, "POST", "/api/v1/links", 400, content="{", headers={"Content-Type": "application/json"})
    send(subjects, "OPTIONS", "/api/v1/links", 200)
    send(subjects, "HEAD", "/api/v1/links", 405)
    send(subjects, "PUT", "/api/v1/links", 405)
