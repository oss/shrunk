"""Public creation contracts tested over real HTTP before each native port."""

import json
from datetime import datetime
from bson import ObjectId
import pytest
from tests.wire import BACKEND, isolated
from tests.wire import servers
from tests.organizations.test_token_routes import token_hash, TOKEN, seed_token  # noqa: F401
from tests.sessions.test_identity_routes_http import send
from tests.organizations.test_org_routes import seed_orgs, ORG


@pytest.fixture(scope="module")
def creation_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("public-create-servers"),
        SHRUNK_LDAP_URI="ldap://shrunk-e2e",
        SHRUNK_LDAP_QUERY_STR="uid={}",
        SHRUNK_LDAP_BASE_DN="dc=testing",
    ) as pair:
        yield pair


@pytest.fixture
def subjects(creation_servers):
    with isolated(creation_servers) as pair:
        yield pair


def create_reply(
    subjects,
    path,
    body,
    headers,
    collection,
    *,
    organization=False,
    expected_owner=None,
    prefix=None,
    pixel_extension=None,
):
    responses = [
        subjects[0].post(
            path, json=body, headers={"X-Request-ID": "identity-route-parity", "Host": "public.example", **headers}
        )
    ]
    response, (_client, db) = (responses[0], subjects)
    assert response.status_code == 201, response.text
    assert response.headers["x-request-id"] == "identity-route-parity"
    assert response.headers["content-type"] == "application/json"
    assert int(response.headers["content-length"]) == len(response.content)
    assert "set-cookie" not in response.headers
    payload = response.json()
    assert response.content == (json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n").encode()
    identifier = payload["organization"]["_id"] if organization else payload["id"]
    assert ObjectId.is_valid(identifier)
    document = db[collection].find_one({"_id": ObjectId(identifier)})
    assert document is not None
    assert isinstance(document["timeCreated"], datetime)
    if organization:
        assert payload == {"organization": {"_id": identifier, "name": body["name"]}}
        assert document["name"] == body["name"]
        assert len(document["members"]) == 1
        member = document["members"][0]
        assert member["netid"] == body["owner_netid"]
        assert member["role"] == "admin"
        assert isinstance(member["timeCreated"], datetime)
        assert document["guests"] == document["domains"] == []
        assert document["deleted"] is False
    else:
        assert payload["alias"] == document["alias"]
        assert document["created_using_api"] is True
        assert document["owner"] == expected_owner
        assert document["is_tracking_pixel_link"] is (pixel_extension is not None)
        assert document["domain"] == ""
        assert document["long_url"] == body.get("long_url", "http://example.com")
        assert document["title"] == body.get("title", "Untitled Link")
        if "alias" in body:
            assert payload["alias"] == prefix + "-" + body["alias"].lower()
        else:
            assert payload["alias"].startswith(prefix + "-")
            assert 4 <= len(payload["alias"].removeprefix(prefix + "-").removesuffix(pixel_extension or "")) <= 8
        if pixel_extension:
            assert payload["alias"].endswith(pixel_extension)
            assert document["is_trackingpixel_legacy_endpoint"] is False
        if "link" in payload:
            assert payload["link"] == "http://public.example/" + payload["alias"]
        assert document["editors"] == document["viewers"] == []
        assert document["deleted"] is False
        assert document["visits"] == document["unique_visits"] == 0
    return responses


@pytest.mark.parametrize(
    "kind",
    [
        "missing-token",
        "bad-token",
        "org-token",
        "permission",
        "unknown-owner",
        "role",
        "admin",
        "facstaff",
        "duplicate",
        "deleted-duplicate",
        "unicode",
        "who",
        "case-sensitive",
    ],
)
def test_public_org_creation(subjects, token_hash, kind):
    seed_orgs(subjects)
    _client, db = subjects
    db.users.insert_one(
        {
            "netid": "DEV_OWNER",
            "roles": [{"role": "admin" if kind == "admin" else "guest" if kind == "role" else "facstaff"}],
        }
    )
    db.users.insert_one({"netid": "absent-owner", "roles": [{"role": "admin"}]})
    seed_token(
        subjects,
        token_hash,
        permissions=["read:organizations"] if kind == "permission" else ["create:organizations"],
        owner={"type": "org", "_id": ORG} if kind == "org-token" else {"type": "netid", "_id": "absent-owner"},
    )
    headers = (
        {}
        if kind == "missing-token"
        else {"Authorization": "Bearer invalid" if kind == "bad-token" else "Bearer " + TOKEN}
    )
    body = {
        "name": {
            "duplicate": "MainOrg",
            "deleted-duplicate": "DeletedOrg",
            "unicode": "Org ☃",
            "who": "who-public",
            "case-sensitive": "mainorg",
        }.get(kind, "New Organization"),
        "owner_netid": "unknownuser" if kind == "unknown-owner" else "DEV_OWNER",
    }
    status = (
        401
        if kind in ("missing-token", "bad-token")
        else 403
        if kind in ("org-token", "permission", "role")
        else 400
        if kind == "unknown-owner"
        else 409
        if kind in ("duplicate", "deleted-duplicate")
        else 201
    )
    if status == 201:
        create_reply(subjects, "/api/v1/organizations", body, headers, "organizations", organization=True)
    else:
        send(subjects, "POST", "/api/v1/organizations", status, json=body, headers=headers)
    _client, db = subjects
    assert db.organizations.count_documents({}) == (5 if status == 201 else 4)
    assert db.users.count_documents({}) == 2


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        {},
        {"name": "x"},
        {"owner_netid": "DEV_OWNER"},
        {"name": "", "owner_netid": "DEV_OWNER"},
        {"name": "x", "owner_netid": ""},
        {"name": 1, "owner_netid": "DEV_OWNER"},
        {"name": "x", "owner_netid": "DEV_OWNER", "extra": 1},
    ],
)
def test_public_org_creation_schema_before_auth(subjects, body):
    reply = send(
        subjects,
        "POST",
        "/api/v1/organizations",
        400,
        content=json.dumps(body),
        headers={"Content-Type": "application/json"},
    )[0]
    assert reply.headers["content-type"].startswith("text/html")
    _client, db = subjects
    assert db.organizations.count_documents({}) == 0


def test_public_org_creation_wrong_content_and_methods(subjects):
    send(
        subjects,
        "POST",
        "/api/v1/organizations",
        400,
        content='{"name":"x","owner_netid":"DEV_OWNER"}',
        headers={"Content-Type": "text/plain"},
    )
    send(subjects, "POST", "/api/v1/organizations", 400, content="{", headers={"Content-Type": "application/json"})
    send(subjects, "OPTIONS", "/api/v1/organizations", 200)
    send(subjects, "PUT", "/api/v1/organizations", 405)
