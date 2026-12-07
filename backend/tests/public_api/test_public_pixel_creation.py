"""Public pixel creation retains its own schema and ownership/error rules."""

import json
from bson import ObjectId
import pytest
from tests.wire import BACKEND, isolated
from tests.wire import servers
from tests.public_api.test_public_creations import create_reply
from tests.organizations.test_token_routes import token_hash, TOKEN, seed_token  # noqa: F401
from tests.sessions.test_identity_routes_http import send
from tests.organizations.test_org_routes import seed_orgs, ORG, OTHER

PATH = "/api/v1/tracking-pixels"


@pytest.fixture(scope="module")
def pixel_creation_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("public-pixel-create-servers"),
        SHRUNK_GOOGLE_SAFEBROWSE_ENABLED="1",
        SHRUNK_GOOGLE_SAFEBROWSE_API_KEY="disposable-test-key",
    ) as pair:
        yield pair


@pytest.fixture
def subjects(pixel_creation_servers):
    with isolated(pixel_creation_servers) as pair:
        yield pair


@pytest.mark.parametrize(
    "kind",
    [
        "missing-token",
        "bad-token",
        "permission",
        "super",
        "org-default",
        "org-explicit",
        "org-mismatch",
        "missing-org",
        "invalid-org",
        "unknown-org",
        "deleted-org",
        "gif",
        "png",
        "unicode-title",
        "pending",
        "denied",
        "approved",
        "blocked",
    ],
)
def test_public_pixel_creation(subjects, token_hash, kind):
    seed_orgs(subjects)
    subjects[1].users.insert_one({"netid": "absent-owner", "roles": [{"role": "admin"}]})
    org_token = kind.startswith("org-")
    seed_token(
        subjects,
        token_hash,
        permissions=["read:tracking-pixels"] if kind == "permission" else ["create:tracking-pixels"],
        owner={"type": "org", "_id": ORG} if org_token else {"type": "netid", "_id": "absent-owner"},
    )
    headers = (
        {}
        if kind == "missing-token"
        else {"Authorization": "Bearer invalid" if kind == "bad-token" else "Bearer " + TOKEN}
    )
    body = {"organization_id": str(ORG)}
    if kind in ("org-default", "missing-org"):
        body.pop("organization_id")
    if kind == "org-mismatch":
        body["organization_id"] = str(OTHER)
    if kind == "invalid-org":
        body["organization_id"] = "g" * 24
    if kind == "unknown-org":
        body["organization_id"] = str(ObjectId("665300000000000000009999"))
    if kind in ("gif", "png"):
        body["tracking_pixel_extension"] = "." + kind
    if kind == "unicode-title":
        body["title"] = "Pixel ☃"
    _client, db = subjects
    if kind == "deleted-org":
        db.organizations.update_one({"_id": ORG}, {"$set": {"deleted": True}})
    if kind in ("pending", "denied", "approved"):
        db.unsafe_links.insert_one({"long_url": "http://example.com", "status": kind})
    if kind == "blocked":
        db.grants.insert_one({"entity": "example.com", "role": "blocked_url"})
    status = (
        401
        if kind in ("missing-token", "bad-token")
        else 403
        if kind in ("permission", "org-mismatch", "invalid-org", "pending", "denied")
        else 400
        if kind in ("missing-org", "unknown-org", "blocked")
        else 201
    )
    if status == 201:
        create_reply(
            subjects,
            PATH,
            body,
            headers,
            "urls",
            expected_owner={"type": "org", "_id": ORG},
            prefix="MainOrg" if org_token else "who",
            pixel_extension=body.get("tracking_pixel_extension", ".png"),
        )
    else:
        reply = send(subjects, "POST", PATH, status, json=body, headers=headers)[0]
        if kind == "invalid-org":
            assert reply.json()["error"]["code"] == "INVALID_ORG_ID_FORMAT"
    _client, db = subjects
    assert db.urls.count_documents({}) == int(status == 201)
    assert db.unsafe_links.count_documents({}) == int(kind in ("pending", "denied", "approved"))
    assert db.users.count_documents({}) == 1


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        {"extra": 1},
        {"title": ""},
        {"tracking_pixel_extension": ".jpg"},
        {"tracking_pixel_extension": ".PNG"},
        {"organization_id": "short"},
        {"long_url": "https://example.com"},
        {"expiration_time": "2028-01-01"},
        {"alias": "publicalias"},
    ],
)
def test_public_pixel_creation_schema_before_auth(subjects, body):
    reply = send(subjects, "POST", PATH, 400, content=json.dumps(body), headers={"Content-Type": "application/json"})[0]
    assert reply.headers["content-type"].startswith("text/html")


def test_public_pixel_creation_media_and_methods(subjects):
    send(subjects, "POST", PATH, 400, content="{}", headers={"Content-Type": "text/plain"})
    send(subjects, "POST", PATH, 400, content="{", headers={"Content-Type": "application/json"})
    send(subjects, "OPTIONS", PATH, 200)
    send(subjects, "HEAD", PATH, 405)
    send(subjects, "PUT", PATH, 405)
