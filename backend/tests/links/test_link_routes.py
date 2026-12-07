"""Link operations checked over HTTP against the public contract."""

import base64
import json
import re
from html import escape
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from bson import ObjectId
import pytest
from tests.wire import BACKEND, isolated
from tests.wire import servers
from tests.sessions.test_identity_routes_http import authenticate, send
from tests.organizations.test_org_routes import seed_orgs, ORG, OTHER

LINK = ObjectId("665300000000000000000001")
MISSING_LINK = ObjectId("665300000000000000000099")


def seed_link(subjects, **changes):
    document = {
        "_id": LINK,
        "title": "Link title",
        "alias": "link-alias",
        "long_url": "https://example.com/path",
        "owner": {"type": "netid", "_id": "DEV_USER"},
        "timeCreated": datetime(2026, 1, 1),
        "deleted": False,
        "visits": 5,
        "unique_visits": 2,
        "editors": [],
        "viewers": [],
    }
    document.update(changes)
    _client, db = subjects
    db.urls.insert_one(document.copy())


@pytest.fixture(scope="module")
def link_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("link-servers"),
        SHRUNK_PUBLIC_ORIGIN="https://links.example",
    ) as pair:
        yield pair


@pytest.fixture
def subjects(link_servers):
    with isolated(link_servers) as pair:
        yield pair


def validation_path(value):
    return "/api/core/link/validate_long_url/" + base64.b32encode(value.encode()).decode()


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_long_url_validation_permissions(subjects, actor):
    authenticate(subjects, actor)
    status = 401 if actor is None else 403 if actor == "blacklisted" else 200
    send(subjects, "GET", validation_path("https://example.com"), status, {"valid": True} if status == 200 else None)


@pytest.mark.parametrize(
    ("value", "valid"),
    [
        ("https://example.com/path", True),
        ("https://blocked.example/path", False),
        ("https://sub.blocked.example/path", False),
        ("https://BLOCKED.EXAMPLE/path", False),
        ("https://phish.example/path", False),
        ("https://phish.example/path   ", False),
        ("https://phish.example/other", True),
        ("http://localhost/", False),
        ("not a URL", False),
        ("https://example.com/é", True),
    ],
)
def test_long_url_validation_blacklists(subjects, value, valid):
    authenticate(subjects, "user")
    _client, db = subjects
    db.grants.insert_many(
        [{"role": "blocked_url", "entity": "blocked.example"}, {"role": "whitelisted", "entity": "example.com"}]
    )
    db.phishTank.insert_one({"url": "https://phish.example/path"})
    expected = {"valid": valid}
    if not valid:
        expected["reason"] = "That long URL is not allowed."
    send(subjects, "GET", validation_path(value), 200, expected)


def test_long_url_validation_methods_and_encoding(subjects):
    authenticate(subjects, "user")
    path = validation_path("https://example.com")
    send(subjects, "HEAD", path, 200)
    send(subjects, "OPTIONS", path, 200)
    send(subjects, "POST", path, 405)
    send(subjects, "GET", path + "/", 404)
    for invalid in ("INVALID", "74======"):
        send(subjects, "GET", "/api/core/link/validate_long_url/" + invalid, 404)


def alias_path(value, kind="duplicate"):
    return f"/api/core/link/validate_{kind}_alias/" + base64.b32encode(value.encode()).decode()


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_duplicate_alias_permissions(subjects, actor):
    authenticate(subjects, actor)
    status = 401 if actor is None else 403 if actor == "blacklisted" else 200
    send(subjects, "GET", alias_path("unused-alias"), status, {"valid": True} if status == 200 else None)


@pytest.mark.parametrize(
    ("stored", "changes", "alias", "valid"),
    [
        ("TakenAlias", {"is_tracking_pixel_link": False}, "takenalias", False),
        ("TakenAlias", {}, "TAKENALIAS", False),
        ("TakenAlias", {"deleted": True}, "TakenAlias", True),
        ("TakenAlias", {"is_tracking_pixel_link": True}, "TakenAlias", True),
        ("TakenAlias", {}, "other-alias", True),
        ("TakenAlias", {}, "Taken.*", True),
        ("TakenAlias", {}, "é-alias", True),
    ],
)
def test_duplicate_alias_records(subjects, stored, changes, alias, valid):
    authenticate(subjects, "user")
    _client, db = subjects
    db.urls.insert_one({"alias": stored, "deleted": False, **changes})
    expected = {"valid": valid}
    if not valid:
        expected["reason"] = "That alias already exists."
    send(subjects, "GET", alias_path(alias), 200, expected)


def test_duplicate_alias_methods_and_encoding(subjects):
    authenticate(subjects, "user")
    path = alias_path("unused-alias")
    send(subjects, "HEAD", path, 200)
    send(subjects, "OPTIONS", path, 200)
    send(subjects, "POST", path, 405)
    send(subjects, "GET", path + "/", 404)
    send(subjects, "GET", "/api/core/link/validate_duplicate_alias/INVALID", 404)


@pytest.fixture(scope="module")
def reserved_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("reserved-alias"),
        SHRUNK_DEV_LOGINS="1",
        SSO_LOGIN_URL="/custom-sso",
    ) as pair:
        yield pair


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_reserved_alias_permissions(subjects, actor):
    authenticate(subjects, actor)
    status = 401 if actor is None else 403 if actor == "blacklisted" else 200
    send(subjects, "GET", alias_path("unused-alias", "reserved"), status, {"valid": True} if status == 200 else None)


@pytest.mark.parametrize("alias", ["api", "link", "alias", "manage", "health", "devlogins", "login", "app"])
def test_reserved_alias_public_routes(subjects, alias):
    authenticate(subjects, "user")
    send(subjects, "GET", alias_path(alias, "reserved"), 200, {"valid": False, "reason": "That alias cannot be used."})


@pytest.mark.parametrize("alias", ["unused-alias", "docs", "redoc", "openapi.json", "LINK", "é-alias"])
def test_reserved_alias_free_values(subjects, alias):
    authenticate(subjects, "user")
    send(subjects, "GET", alias_path(alias, "reserved"), 200, {"valid": True})


def test_reserved_alias_configured_sso(reserved_servers):
    with isolated(reserved_servers) as pair:
        authenticate(pair, "user")
        send(
            pair,
            "GET",
            alias_path("custom-sso", "reserved"),
            200,
            {"valid": False, "reason": "That alias cannot be used."},
        )


def test_reserved_alias_disabled_dev_routes(link_servers, config_file, tmp_path, request):
    with isolated(link_servers) as login_pair:
        authenticate(login_pair, "user")
        with servers(
            config_file,
            tmp_path,
            SHRUNK_DEV_LOGINS="0",
            SSO_LOGIN_URL="/custom-sso",
        ) as pair:
            (client, db), (login_client, login_db) = (pair, login_pair)
            client.cookies.update(login_client.cookies)
            db.users.insert_one(login_db.users.find_one({"netid": "DEV_USER"}))
            db.browser_sessions.insert_many(list(login_db.browser_sessions.find({"netid": "DEV_USER"})))
            for alias in ("devlogins", "login"):
                send(pair, "GET", alias_path(alias, "reserved"), 200, {"valid": True})
            send(
                pair,
                "GET",
                alias_path("custom-sso", "reserved"),
                200,
                {"valid": False, "reason": "That alias cannot be used."},
            )


def test_reserved_alias_methods_and_encoding(subjects):
    authenticate(subjects, "user")
    path = alias_path("unused-alias", "reserved")
    send(subjects, "HEAD", path, 200)
    send(subjects, "OPTIONS", path, 200)
    send(subjects, "POST", path, 405)
    send(subjects, "GET", path + "/", 404)
    send(subjects, "GET", "/api/core/link/validate_reserved_alias/INVALID", 404)


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_get_link_permissions(subjects, actor):
    seed_link(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 200 if actor in ("user", "admin") else 403
    reply = send(subjects, "GET", f"/api/core/link/{LINK}", status)[0]
    if status == 200:
        assert reply.json()["may_edit"] is True
        assert reply.json()["may_transfer"] is True


@pytest.mark.parametrize(
    ("owner", "editors", "viewers", "status", "edit", "transfer"),
    [
        ({"type": "netid", "_id": "other"}, [], [], 403, False, False),
        ({"type": "netid", "_id": "other"}, [{"type": "netid", "_id": "DEV_USER"}], [], 200, True, False),
        ({"type": "netid", "_id": "other"}, [], [{"type": "netid", "_id": "DEV_USER"}], 200, False, False),
        ({"type": "org", "_id": ORG}, [], [], 200, True, True),
        ({"type": "netid", "_id": "other"}, [], [{"type": "org", "_id": ORG}], 200, False, False),
        (
            {"type": "netid", "_id": "other"},
            [{"type": "org", "_id": ORG}],
            [{"type": "org", "_id": ORG}],
            200,
            True,
            False,
        ),
        ({"type": "netid", "_id": "other"}, [{"type": "org", "_id": ORG}], [], 403, False, False),
    ],
)
def test_get_link_acl_and_org_ownership(subjects, owner, editors, viewers, status, edit, transfer):
    seed_orgs(subjects)
    seed_link(subjects, owner=owner, editors=editors, viewers=viewers)
    authenticate(subjects, "user")
    reply = send(subjects, "GET", f"/api/core/link/{LINK}", status)[0]
    if status == 200:
        assert reply.json()["may_edit"] is edit
        assert reply.json()["may_transfer"] is transfer
        if owner["type"] == "org":
            assert reply.json()["owner"]["org_name"] == "MainOrg"


@pytest.mark.parametrize("actor", ["user", "admin"])
def test_get_link_deleted_and_legacy_fields(subjects, actor):
    seed_link(subjects, deleted=True, deleted_by="deleter", deleted_time=datetime(2026, 2, 1))
    authenticate(subjects, actor)
    reply = send(subjects, "GET", f"/api/core/link/{LINK}", 200 if actor == "admin" else 404)[0]
    if actor == "admin":
        assert reply.json()["may_transfer"] is False
        assert reply.json()["deletion_info"] == {"deleted_by": "deleter", "delete_time": "2026-02-01T00:00:00+00:00"}
        assert reply.json()["domain"] is None
        assert reply.json()["expiration_time"] is None
        assert reply.json()["is_tracking_pixel_link"] is False


def test_get_link_acl_enrichment_and_field_filtering(subjects):
    seed_orgs(subjects)
    seed_link(
        subjects,
        editors=[{"type": "org", "_id": str(ORG)}, {"type": "org", "_id": "bad"}],
        viewers=[{"type": "org", "_id": OTHER}],
        ownership_transfer_history=[{"secret": "excluded"}],
        expiration_time=datetime(2020, 1, 1),
        domain="custom",
        is_tracking_pixel_link=True,
    )
    authenticate(subjects, "user")
    reply = send(subjects, "GET", f"/api/core/link/{LINK}", 200)[0].json()
    assert reply["editors"] == [{"type": "org", "_id": str(ORG), "org_name": "MainOrg"}, {"type": "org", "_id": "bad"}]
    assert reply["viewers"] == [{"type": "org", "_id": str(OTHER), "org_name": "OtherOrg"}]
    assert "ownership_transfer_history" not in reply
    assert reply["is_tracking_pixel_link"] is True
    assert reply["expiration_time"] == "2020-01-01T00:00:00+00:00"


def test_get_link_missing_legacy_and_methods(subjects):
    seed_link(subjects, alias="who-public")
    _client, db = subjects
    db.urls.update_one({"_id": LINK}, {"$unset": {"editors": "", "viewers": ""}})
    authenticate(subjects, "user")
    reply = send(subjects, "GET", f"/api/core/link/{LINK}", 200)[0]
    assert reply.json()["editors"] == reply.json()["viewers"] == []
    send(subjects, "GET", f"/api/core/link/{MISSING_LINK}", 404)
    send(subjects, "HEAD", f"/api/core/link/{LINK}", 200)
    send(subjects, "OPTIONS", f"/api/core/link/{LINK}", 200)
    send(subjects, "POST", f"/api/core/link/{LINK}", 405)
    send(subjects, "GET", f"/api/core/link/{LINK}/", 404)
    send(subjects, "GET", "/api/core/link/bad", 404)


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_delete_link_permissions(subjects, actor):
    seed_link(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 204 if actor in ("user", "admin") else 403
    send(subjects, "DELETE", f"/api/core/link/{LINK}", status)
    _client, db = subjects
    doc = db.urls.find_one({"_id": LINK})
    assert doc["deleted"] is (status == 204)
    if status == 204:
        assert doc["deleted_by"] == f"DEV_{actor.upper()}"
        assert isinstance(doc["deleted_time"], datetime)
        assert doc["owner"] == {"type": "netid", "_id": "DEV_USER"}
        assert doc["visits"] == 5


@pytest.mark.parametrize("actor", ["user", "facstaff", "guest", "admin"])
def test_delete_link_org_owner(subjects, actor):
    seed_orgs(subjects)
    seed_link(subjects, owner={"type": "org", "_id": ORG})
    authenticate(subjects, actor)
    status = 204 if actor in ("facstaff", "admin") else 403
    send(subjects, "DELETE", f"/api/core/link/{LINK}", status)
    assert all((subjects[1].urls.find_one({"_id": LINK})["deleted"] is (status == 204),))


@pytest.mark.parametrize("actor", ["user", "admin"])
def test_delete_link_protected_alias_and_repeat(subjects, actor):
    seed_link(subjects, alias="who-protected")
    authenticate(subjects, actor)
    send(subjects, "DELETE", f"/api/core/link/{LINK}", 204 if actor == "admin" else 403)
    if actor == "admin":
        send(subjects, "DELETE", f"/api/core/link/{LINK}", 500)


def test_delete_link_missing_and_methods(subjects):
    authenticate(subjects, "admin")
    send(subjects, "DELETE", f"/api/core/link/{MISSING_LINK}", 404)
    send(subjects, "DELETE", "/api/core/link/bad", 405)
    send(subjects, "OPTIONS", f"/api/core/link/{LINK}", 200)
    send(subjects, "PUT", f"/api/core/link/{LINK}", 405)


def seed_visits(subjects):
    _client, db = subjects
    db.visits.insert_many(
        [
            {
                "link_id": LINK,
                "alias": "link-alias",
                "tracking_id": tracking,
                "time": datetime(2026, 1, 2),
                "source_ip": "192.0.2.1",
                "source": source,
                "country_code": country,
                "state_code": state,
                "user_agent": "Mozilla/5.0 Firefox/125.0",
                "referer": None,
            }
            for tracking, source, country, state in [
                ("one", "mail", "US", "NJ"),
                ("one", "mail", "US", "NJ"),
                ("two", "web", "CA", None),
            ]
        ]
    )
    db.visits.insert_one({"link_id": MISSING_LINK, "tracking_id": "other"})


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_clear_visits_permissions_and_effects(subjects, actor):
    seed_link(subjects)
    seed_visits(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 204 if actor in ("user", "admin") else 403
    send(subjects, "POST", f"/api/core/link/{LINK}/clear_visits", status)
    _client, db = subjects
    link = db.urls.find_one({"_id": LINK})
    assert link["visits"] == (0 if status == 204 else 5)
    assert link["unique_visits"] == (0 if status == 204 else 2)
    assert db.visits.count_documents({"link_id": LINK}) == (0 if status == 204 else 3)
    assert db.visits.count_documents({"link_id": MISSING_LINK}) == 1
    assert link["deleted"] is False


@pytest.mark.parametrize("actor", ["user", "facstaff", "guest", "admin"])
def test_clear_visits_org_permissions(subjects, actor):
    seed_orgs(subjects)
    seed_link(subjects, owner={"type": "org", "_id": ORG})
    authenticate(subjects, actor)
    send(subjects, "POST", f"/api/core/link/{LINK}/clear_visits", 204 if actor in ("facstaff", "admin") else 403)


def test_clear_visits_deleted_repeat_missing_and_methods(subjects):
    seed_link(subjects, deleted=True)
    seed_visits(subjects)
    authenticate(subjects, "user")
    path = f"/api/core/link/{LINK}/clear_visits"
    send(subjects, "POST", path, 204)
    send(subjects, "POST", path, 204)
    send(subjects, "POST", f"/api/core/link/{MISSING_LINK}/clear_visits", 404)
    send(subjects, "POST", "/api/core/link/bad/clear_visits", 404)
    send(subjects, "GET", path, 405)
    send(subjects, "OPTIONS", path, 200)
    assert all((subjects[1].urls.find_one({"_id": LINK})["deleted"] is True,))


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_revert_link_permissions(subjects, actor):
    seed_link(subjects, expiration_time=datetime(2020, 1, 1))
    authenticate(subjects, actor)
    status = 401 if actor is None else 204 if actor in ("user", "admin") else 403
    send(subjects, "POST", f"/api/core/link/{LINK}/revert", status)
    _client, db = subjects
    assert db.urls.find_one({"_id": LINK})["expiration_time"] == (None if status == 204 else datetime(2020, 1, 1))


@pytest.mark.parametrize("kind", ["editor", "org-member", "reserved", "deleted", "pixel", "no-expiration"])
def test_revert_link_cases(subjects, kind):
    changes = {"expiration_time": datetime(2020, 1, 1)}
    if kind == "editor":
        changes.update(owner={"type": "netid", "_id": "other"}, editors=[{"type": "netid", "_id": "DEV_USER"}])
    if kind == "org-member":
        seed_orgs(subjects)
        changes["owner"] = {"type": "org", "_id": ORG}
    if kind == "reserved":
        changes["alias"] = "health"
    if kind == "deleted":
        changes.update(deleted=True, alias="health")
    if kind == "pixel":
        changes["is_tracking_pixel_link"] = True
    if kind == "no-expiration":
        changes.pop("expiration_time")
    seed_link(subjects, **changes)
    authenticate(subjects, "user")
    status = 400 if kind == "reserved" else 204
    send(subjects, "POST", f"/api/core/link/{LINK}/revert", status)
    _client, db = subjects
    doc = db.urls.find_one({"_id": LINK})
    assert doc.get("expiration_time") == (datetime(2020, 1, 1) if status == 400 else None)
    assert doc["deleted"] is (kind == "deleted")
    assert doc["visits"] == 5


def test_revert_link_repeat_missing_and_methods(subjects):
    seed_link(subjects)
    authenticate(subjects, "user")
    path = f"/api/core/link/{LINK}/revert"
    send(subjects, "POST", path, 204)
    send(subjects, "POST", path, 204)
    send(subjects, "POST", f"/api/core/link/{MISSING_LINK}/revert", 404)
    send(subjects, "POST", "/api/core/link/bad/revert", 404)
    send(subjects, "GET", path, 405)
    send(subjects, "OPTIONS", path, 200)


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_active_request_permissions(subjects, actor):
    seed_link(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 200 if actor in ("user", "admin") else 403
    send(
        subjects,
        "GET",
        f"/api/core/link/{LINK}/active_request_exists",
        status,
        False if status == 200 else None,
    )


@pytest.mark.parametrize("state", ["pending", "accepted", "denied", "other-user", "other-link"])
def test_active_request_state_scope(subjects, state):
    seed_link(subjects)
    authenticate(subjects, "user")
    _client, db = subjects
    db.access_requests.insert_one(
        {
            "link_id": MISSING_LINK if state == "other-link" else LINK,
            "requesting_netid": "other" if state == "other-user" else "DEV_USER",
            "state": state if state in ("accepted", "denied") else "pending",
            "token": b"0123456789abcdef",
        }
    )
    send(subjects, "GET", f"/api/core/link/{LINK}/active_request_exists", 200, state == "pending")
    assert all((subjects[1].access_requests.count_documents({}) == 1,))


def test_active_request_deleted_shared_org_missing_and_methods(subjects):
    seed_orgs(subjects)
    seed_link(subjects, owner={"type": "org", "_id": ORG}, deleted=True)
    authenticate(subjects, "guest")
    path = f"/api/core/link/{LINK}/active_request_exists"
    send(subjects, "GET", path, 200, False)
    send(subjects, "HEAD", path, 200)
    send(subjects, "OPTIONS", path, 200)
    send(subjects, "POST", path, 405)
    send(subjects, "GET", f"/api/core/link/{MISSING_LINK}/active_request_exists", 404)
    send(subjects, "GET", "/api/core/link/bad/active_request_exists", 404)


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_cancel_request_permissions_and_scope(subjects, actor):
    seed_link(subjects)
    authenticate(subjects, actor)
    netid = (
        "DEV_USER" if actor == "blacklisted" else "DEV_PWR_USER" if actor == "power" else f"DEV_{str(actor).upper()}"
    )
    _client, db = subjects
    db.access_requests.insert_many(
        [
            {"link_id": LINK, "requesting_netid": netid, "state": "pending", "token": b"1" * 16},
            {"link_id": LINK, "requesting_netid": netid, "state": "accepted", "token": b"2" * 16},
            {"link_id": LINK, "requesting_netid": "other", "state": "pending", "token": b"3" * 16},
            {"link_id": MISSING_LINK, "requesting_netid": netid, "state": "pending", "token": b"4" * 16},
        ]
    )
    status = 401 if actor is None else 204 if actor in ("user", "admin") else 403
    send(subjects, "POST", f"/api/core/link/{LINK}/cancel_request_edit_access", status)
    _client, db = subjects
    assert db.access_requests.count_documents({"link_id": LINK, "requesting_netid": netid}) == (
        0 if status == 204 else 2
    )
    assert db.access_requests.count_documents({"requesting_netid": "other"}) == 1
    assert db.access_requests.count_documents({"link_id": MISSING_LINK}) == 1


@pytest.mark.parametrize("kind", ["viewer", "guest", "deleted"])
def test_cancel_request_visible_links(subjects, kind):
    changes = {}
    if kind == "viewer":
        changes.update(owner={"type": "netid", "_id": "other"}, viewers=[{"type": "netid", "_id": "DEV_USER"}])
    if kind == "guest":
        seed_orgs(subjects)
        changes["owner"] = {"type": "org", "_id": ORG}
    if kind == "deleted":
        changes["deleted"] = True
    seed_link(subjects, **changes)
    authenticate(subjects, "guest" if kind == "guest" else "user")
    send(subjects, "POST", f"/api/core/link/{LINK}/cancel_request_edit_access", 204)


def test_cancel_request_repeat_missing_body_and_methods(subjects):
    seed_link(subjects)
    authenticate(subjects, "user")
    path = f"/api/core/link/{LINK}/cancel_request_edit_access"
    send(subjects, "POST", path, 204)
    send(subjects, "POST", path, 204, content="not-json", headers={"Content-Type": "application/json"})
    send(subjects, "POST", f"/api/core/link/{MISSING_LINK}/cancel_request_edit_access", 404)
    send(subjects, "POST", "/api/core/link/bad/cancel_request_edit_access", 404)
    send(subjects, "GET", path, 405)
    send(subjects, "OPTIONS", path, 200)


def check_request_mail(subjects, netid, owner, title, count=1):
    _client, db = subjects
    requests = list(db.access_requests.find({"link_id": LINK}))
    events = list(db.mail_events.find({}, {"_id": 0}))
    assert len(requests) == len(events) == count
    assert len({request["token"] for request in requests}) == count
    root = "https://links.example/"
    for record, event in zip(requests, events):
        assert record["state"] == "pending"
        assert record["requesting_netid"] == netid
        assert isinstance(record["created_at"], datetime)
        assert record["resolved_at"] is None
        assert len(record["token"]) == 16
        assert event["on_event_loop"] is False
        assert event["recipient_list"] == [f"{owner}@rutgers.edu"]
        assert event["from_email"] == "go-support@oit.rutgers.edu"
        assert title in event["message"]
        assert escape(title) in event["html_message"]
        for action in ("accept", "deny"):
            url = f"{root}api/core/access_request/{record['token'].hex()}/{action}"
            assert url in event["message"]
            assert url in event["html_message"]


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_request_edit_permissions_and_mail(subjects, actor):
    seed_link(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 204 if actor in ("user", "admin") else 403
    send(subjects, "POST", f"/api/core/link/{LINK}/request_edit_access", status)
    if status == 204:
        check_request_mail(subjects, f"DEV_{actor.upper()}", "DEV_USER", "Link title")
    else:
        assert all(
            (subjects[1].access_requests.count_documents({}) == subjects[1].mail_events.count_documents({}) == 0,)
        )


@pytest.mark.parametrize("kind", ["viewer", "editor", "deleted", "pixel", "malicious-title"])
def test_request_edit_cases_and_repeat(subjects, kind):
    changes = {"owner": {"type": "netid", "_id": "DEV_OWNER"}, "viewers": [{"type": "netid", "_id": "DEV_USER"}]}
    if kind == "editor":
        changes.update(viewers=[], editors=[{"type": "netid", "_id": "DEV_USER"}])
    if kind == "deleted":
        changes["deleted"] = True
    if kind == "pixel":
        changes["is_tracking_pixel_link"] = True
    if kind == "malicious-title":
        changes["title"] = '<img src="x" onerror="alert(1)"> & title'
    seed_link(subjects, **changes)
    authenticate(subjects, "user")
    path = f"/api/core/link/{LINK}/request_edit_access"
    send(subjects, "POST", path, 204)
    send(subjects, "POST", path, 204)
    check_request_mail(subjects, "DEV_USER", "DEV_OWNER", changes.get("title", "Link title"), count=2)
    if kind == "malicious-title":
        assert all(("&lt;img" in subjects[1].mail_events.find_one()["html_message"],))


@pytest.mark.parametrize("actor", ["user", "admin", "guest"])
def test_request_edit_org_not_supported(subjects, actor):
    seed_orgs(subjects)
    seed_link(subjects, owner={"type": "org", "_id": ORG})
    authenticate(subjects, actor)
    send(
        subjects,
        "POST",
        f"/api/core/link/{LINK}/request_edit_access",
        400,
        {"message": "Requesting edit access is not supported for links owned by an organization"},
    )
    assert all((subjects[1].access_requests.count_documents({}) == 0,))


def test_request_edit_missing_and_methods(subjects):
    authenticate(subjects, "user")
    path = f"/api/core/link/{LINK}/request_edit_access"
    send(subjects, "POST", path, 404)
    send(subjects, "POST", "/api/core/link/bad/request_edit_access", 404)
    send(subjects, "GET", path, 405)
    send(subjects, "OPTIONS", path, 200)


def test_request_edit_forwarded_scheme(subjects):
    seed_link(subjects)
    authenticate(subjects, "user")
    send(subjects, "POST", f"/api/core/link/{LINK}/request_edit_access", 204, headers={"X-Forwarded-Proto": "https"})
    check_request_mail(subjects, "DEV_USER", "DEV_USER", "Link title")


@pytest.fixture(scope="module")
def mail_fail_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("mail-failure"),
        MAIL_SERVER="smtp-fail.testing",
    ) as pair:
        yield pair


def test_request_edit_smtp_failure_keeps_pending_request(mail_fail_servers):
    with isolated(mail_fail_servers) as subjects:
        seed_link(subjects)
        authenticate(subjects, "user")
        send(subjects, "POST", f"/api/core/link/{LINK}/request_edit_access", 500)
        _client, db = subjects
        assert db.access_requests.count_documents({"link_id": LINK, "state": "pending"}) == 1
        assert db.mail_events.count_documents({}) == 0


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_modify_acl_permissions(subjects, actor):
    seed_link(subjects)
    authenticate(subjects, actor)
    entry = {"type": "netid", "_id": "DEV_COLLABORATOR"}
    status = 401 if actor is None else 204 if actor in ("user", "admin") else 403
    send(
        subjects,
        "PATCH",
        f"/api/core/link/{LINK}/acl",
        status,
        json={"entry": entry, "acl": "editors", "action": "add"},
    )
    _client, db = subjects
    doc = db.urls.find_one({"_id": LINK})
    assert doc["editors"] == doc["viewers"] == ([entry] if status == 204 else [])


@pytest.mark.parametrize(
    "kind", ["editor-add", "viewer-add", "editor-remove", "viewer-remove", "owner", "org", "extra"]
)
def test_modify_acl_changes(subjects, kind):
    entry = {"type": "netid", "_id": "DEV_COLLABORATOR"}
    changes = {}
    if kind.endswith("remove"):
        changes = {"editors": [entry], "viewers": [entry]}
    if kind == "owner":
        entry = {"type": "netid", "_id": "DEV_USER"}
    if kind == "org":
        seed_orgs(subjects)
        entry = {"type": "org", "_id": str(OTHER)}
    if kind == "extra":
        entry["marker"] = "preserved"
    seed_link(subjects, **changes)
    authenticate(subjects, "user")
    acl = "viewers" if kind.startswith("viewer") else "editors"
    action = "remove" if kind.endswith("remove") else "add"
    payload = {"entry": entry, "acl": acl, "action": action}
    send(subjects, "PATCH", f"/api/core/link/{LINK}/acl", 204, json=payload)
    send(subjects, "PATCH", f"/api/core/link/{LINK}/acl", 204, json=payload)
    stored = {**entry, "_id": OTHER} if kind == "org" else entry
    _client, db = subjects
    doc = db.urls.find_one({"_id": LINK})
    assert doc["editors"] == ([] if kind in ("owner", "viewer-add", "editor-remove", "viewer-remove") else [stored])
    assert doc["viewers"] == ([] if kind in ("owner", "viewer-remove") else [stored])


@pytest.mark.parametrize(
    ("entry", "code"),
    [
        ({"type": "org", "_id": "bad"}, "INVALID_ORGANIZATION"),
        ({"type": "org", "_id": str(MISSING_LINK)}, "INVALID_COLLABORATOR"),
        ({"type": "netid", "_id": "missing-ldap"}, "INVALID_COLLABORATOR"),
    ],
)
def test_modify_acl_invalid_targets(subjects, entry, code):
    seed_link(subjects)
    authenticate(subjects, "user")
    reply = send(
        subjects, "PATCH", f"/api/core/link/{LINK}/acl", 400, json={"entry": entry, "acl": "viewers", "action": "add"}
    )[0]
    assert reply.json()["error"]["code"] == code
    assert all((subjects[1].urls.find_one({"_id": LINK})["viewers"] == [],))


@pytest.mark.parametrize(
    "body", [None, {}, [], "text", {"entry": {"type": "netid", "_id": "DEV_NEW"}, "acl": "invalid", "action": "add"}]
)
def test_modify_acl_schema_before_auth(subjects, body):
    send(
        subjects,
        "PATCH",
        f"/api/core/link/{LINK}/acl",
        400,
        content="null" if body is None else json.dumps(body),
        headers={"Content-Type": "application/json"},
    )


def test_modify_acl_legacy_deleted_org_and_methods(subjects):
    seed_orgs(subjects)
    seed_link(subjects, owner={"type": "org", "_id": ORG}, deleted=True)
    authenticate(subjects, "guest")
    entry = {"type": "netid", "_id": "DEV_NEW"}
    payload = {"entry": entry, "acl": "editors", "action": "add"}
    path = f"/api/core/link/{LINK}/acl"
    send(subjects, "PATCH", path, 204, json=payload)
    send(subjects, "PATCH", f"/api/core/link/{MISSING_LINK}/acl", 404, json=payload)
    send(subjects, "PATCH", "/api/core/link/bad/acl", 404, json=payload)
    send(subjects, "GET", path, 405)
    send(subjects, "OPTIONS", path, 200)


def create_pair(subjects, body, status=201):
    replies = send(
        subjects, "POST", "/api/core/link", status, dynamic_fields=("id", "alias") if status == 201 else (), json=body
    )
    if status == 201:
        (client, db), reply = (subjects, replies[0])
        result = reply.json()
        assert ObjectId.is_valid(result["id"])
        doc = db.urls.find_one({"_id": ObjectId(result["id"])})
        assert doc["alias"] == result["alias"]
        assert doc["visits"] == doc["unique_visits"] == 0
        assert doc["deleted"] is False
        assert isinstance(doc["timeCreated"], datetime)
        if "alias" in body:
            assert result["alias"] == body["alias"].lower()
        else:
            assert re.fullmatch(r"[0-9a-z]{4,8}(\.(gif|png))?", result["alias"])
    return replies


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_create_link_permissions(subjects, actor):
    seed_orgs(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 403 if actor == "blacklisted" else 201
    create_pair(subjects, {"long_url": "https://example.com/new"}, status)
    _client, db = subjects
    assert db.urls.count_documents({}) == (1 if status == 201 else 0)
    if status == 201:
        doc = db.urls.find_one()
        assert doc["title"] == "Untitled Link"
        netid = "DEV_PWR_USER" if actor == "power" else f"DEV_{actor.upper()}"
        assert doc["owner"] == ({"type": "org", "_id": ORG} if actor == "guest" else {"type": "netid", "_id": netid})


def test_create_link_guest_without_organization_is_denied(subjects):
    authenticate(subjects, "guest")
    create_pair(subjects, {"long_url": "https://example.com/new"}, 403)
    assert subjects[1].urls.count_documents({}) == 0


@pytest.mark.parametrize(
    "kind", ["custom", "pixel-png", "pixel-gif", "expiration", "org", "guest-forced-org", "acl", "domain"]
)
def test_create_link_options(subjects, kind):
    seed_orgs(subjects)
    actor = "guest" if kind == "guest-forced-org" else "user" if kind == "org" else "admin"
    authenticate(subjects, actor)
    body = {"long_url": "https://example.com/new", "title": "New title"}
    if kind == "custom":
        body["alias"] = "Mixed-Alias"
    if kind.startswith("pixel"):
        body = {"is_tracking_pixel_link": True}
        if kind == "pixel-gif":
            body["tracking_pixel_extension"] = ".gif"
    if kind == "expiration":
        body["expiration_time"] = "2028-01-01T08:00:00-05:00"
    if kind == "org":
        body["org_id"] = str(ORG)
    if kind == "guest-forced-org":
        body["org_id"] = "invalid-but-forced-to-membership"
    if kind == "acl":
        body.update(
            editors=[{"type": "org", "_id": str(OTHER), "marker": "extra"}],
            viewers=[{"type": "netid", "_id": "DEV_VIEWER"}],
        )
    if kind == "domain":
        body["domain"] = "custom"
    create_pair(subjects, body)
    _client, db = subjects
    doc = db.urls.find_one()
    assert doc["created_using_api"] is False
    assert doc["creator_ip"] == "127.0.0.1"
    if kind.startswith("pixel"):
        assert doc["is_tracking_pixel_link"] is True
        assert doc["is_trackingpixel_legacy_endpoint"] is False
        assert doc["long_url"] == "http://example.com"
        assert doc["alias"].endswith(".gif" if kind == "pixel-gif" else ".png")
    if kind == "expiration":
        assert doc["expiration_time"] == datetime(2028, 1, 1, 13)
    if kind == "acl":
        assert doc["editors"] == [{"type": "org", "_id": OTHER, "marker": "extra"}]
        assert doc["viewers"] == [{"type": "netid", "_id": "DEV_VIEWER"}]
    if kind in ("org", "guest-forced-org"):
        assert doc["owner"] == {"type": "org", "_id": ORG}


@pytest.mark.parametrize("actor", ["user", "facstaff", "guest", "power", "admin"])
def test_create_link_custom_alias_permission(subjects, actor):
    seed_orgs(subjects)
    authenticate(subjects, actor)
    create_pair(
        subjects,
        {"long_url": "https://example.com", "alias": "custom-alias"},
        201 if actor in ("power", "admin") else 403,
    )


@pytest.mark.parametrize(
    "kind",
    [
        "missing-url",
        "bad-org",
        "missing-org",
        "org-nonmember",
        "alias-invalid",
        "alias-reserved",
        "alias-duplicate",
        "invalid-collaborator",
    ],
)
def test_create_link_errors(subjects, kind):
    seed_orgs(subjects)
    authenticate(subjects, "admin")
    body = {"long_url": "https://example.com/new"}
    status = 400
    if kind == "missing-url":
        body = {}
    if kind == "bad-org":
        body["org_id"] = "bad"
    if kind == "missing-org":
        body["org_id"] = str(MISSING_LINK)
    if kind == "org-nonmember":
        body["org_id"] = str(ORG)
        status = 403
    if kind == "alias-invalid":
        body["alias"] = "bad/alias"
    if kind == "alias-reserved":
        body["alias"] = "health"
    if kind == "alias-duplicate":
        seed_link(subjects, alias="existing")
        body["alias"] = "existing"
    if kind == "invalid-collaborator":
        body["viewers"] = [{"type": "netid", "_id": "missing-ldap"}]
    create_pair(subjects, body, status)
    assert all((subjects[1].urls.count_documents({}) == (1 if kind == "alias-duplicate" else 0),))


@pytest.mark.parametrize(
    "kind", ["blocked", "phish", "malware", "pending", "denied", "approved", "admin-bypass", "user-bypass"]
)
def test_create_link_security(subjects, kind):
    actor = "user" if kind == "user-bypass" else "admin"
    authenticate(subjects, actor)
    url = (
        "https://malware.testing.google.test/"
        if kind in ("malware", "approved", "admin-bypass", "user-bypass")
        else "https://bad.example/path"
    )
    _client, db = subjects
    if kind == "blocked":
        db.grants.insert_one({"role": "blocked_url", "entity": "bad.example"})
    if kind == "phish":
        db.phishTank.insert_one({"url": url})
    if kind in ("pending", "denied", "approved"):
        db.unsafe_links.insert_one({"long_url": url, "status": kind})
    body = {"long_url": url}
    if kind.endswith("bypass"):
        body["bypass_security_measures"] = True
    status = 201 if kind in ("approved", "admin-bypass") else 403
    create_pair(subjects, body, status)
    _client, db = subjects
    assert db.urls.count_documents({}) == (1 if status == 201 else 0)
    if kind == "malware":
        record = db.unsafe_links.find_one()
        assert record["status"] == "pending"
        assert record["netid_of_last_modifier"] is None
        assert record["owner"] == {"type": "netid", "_id": "DEV_ADMIN"}


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        "text",
        {"title": ""},
        {"long_url": 1},
        {"extra": "field"},
        {"is_tracking_pixel_link": "true"},
        {"expiration_time": "invalid"},
    ],
)
def test_create_link_schema_before_auth(subjects, body):
    send(
        subjects, "POST", "/api/core/link", 400, content=json.dumps(body), headers={"Content-Type": "application/json"}
    )


def test_create_link_methods(subjects):
    send(subjects, "OPTIONS", "/api/core/link", 200)
    send(subjects, "GET", "/api/core/link", 405)
    send(subjects, "POST", "/api/core/link/", 404, json={})


def test_create_link_alias_race(subjects):
    authenticate(subjects, "admin")
    client, db = subjects

    def create():
        return client.post("/api/core/link", json={"long_url": "https://example.com/race", "alias": "same-alias"})

    with ThreadPoolExecutor(max_workers=3) as executor:
        responses = list(executor.map(lambda _index: create(), range(3)))
    assert sorted(response.status_code for response in responses) == [201, 400, 400]
    for response in responses:
        if response.status_code == 400:
            assert response.json()["error"]["code"] == "INVALID_ALIAS"
    assert db.urls.count_documents({"alias": "same-alias"}) == 1
    send(subjects, "OPTIONS", "/api/core/link", 200)


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_modify_link_permissions(subjects, actor):
    seed_link(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 204 if actor in ("user", "admin") else 403
    send(subjects, "PATCH", f"/api/core/link/{LINK}", status, json={"title": "Changed"})
    assert all((subjects[1].urls.find_one({"_id": LINK})["title"] == ("Changed" if status == 204 else "Link title"),))


@pytest.mark.parametrize(
    "kind",
    [
        "title-url",
        "expiration",
        "clear-expiration",
        "no-op",
        "ignored-fields",
        "deleted",
        "editor",
        "org-member",
        "alias",
    ],
)
def test_modify_link_fields_and_access(subjects, kind):
    changes, body = {}, {}
    if kind == "title-url":
        body = {"title": "Updated", "long_url": "https://example.com/updated"}
    if kind == "expiration":
        body = {"expiration_time": "2028-01-01T08:00:00-05:00"}
    if kind == "clear-expiration":
        changes["expiration_time"] = datetime(2020, 1, 1)
        body["expiration_time"] = None
    if kind == "ignored-fields":
        body = {"created_time": "2028-01-01", "ignored": "reject read-only and unknown fields"}
    if kind == "deleted":
        changes["deleted"] = True
        body["title"] = "Deleted updated"
    if kind == "editor":
        changes.update(owner={"type": "netid", "_id": "other"}, editors=[{"type": "netid", "_id": "DEV_USER"}])
        body["title"] = "Editor updated"
    if kind == "org-member":
        seed_orgs(subjects)
        changes["owner"] = {"type": "org", "_id": ORG}
        body["title"] = "Org updated"
    if kind == "alias":
        body["alias"] = "NewAlias"
    seed_link(subjects, **changes)
    authenticate(subjects, "admin" if kind == "alias" else "user")
    send(subjects, "PATCH", f"/api/core/link/{LINK}", 400 if kind == "ignored-fields" else 204, json=body)
    docs = [subjects[1].urls.find_one({"_id": LINK}, {"_id": 0})]
    if kind == "alias":
        assert docs[0]["alias"] == "newalias"
    if kind == "expiration":
        assert docs[0]["expiration_time"] == datetime(2028, 1, 1, 13)
    if kind == "clear-expiration":
        assert docs[0]["expiration_time"] is None


@pytest.mark.parametrize("kind", ["user-to-user", "user-to-org", "org-to-user", "org-to-org"])
def test_modify_link_owner_history_and_acl(subjects, kind):
    seed_orgs(subjects)
    previous = {"type": "org", "_id": ORG} if kind.startswith("org") else {"type": "netid", "_id": "DEV_USER"}
    owner = {"type": "org", "_id": str(OTHER)} if kind.endswith("org") else {"type": "netid", "_id": "DEV_NEW_OWNER"}
    seed_link(
        subjects, owner=previous, editors=[{"type": "org", "_id": OTHER}], viewers=[{"type": "org", "_id": OTHER}]
    )
    authenticate(subjects, "admin")
    send(subjects, "PATCH", f"/api/core/link/{LINK}", 204, json={"owner": owner})
    target = {**owner, "_id": OTHER} if owner["type"] == "org" else owner
    _client, db = subjects
    doc = db.urls.find_one({"_id": LINK}, {"_id": 0})
    history = doc["ownership_transfer_history"][-1]
    assert history["from"] == previous
    assert history["to"] == doc["owner"] == target
    assert isinstance(history.pop("timestamp"), datetime)
    if target["type"] == "org":
        assert all(entry["_id"] != OTHER for entry in doc["editors"] + doc["viewers"])
    if previous["type"] == "org" and target["type"] == "netid":
        assert previous in doc["editors"]
        assert previous in doc["viewers"]


@pytest.mark.parametrize(
    ("kind", "status"),
    [
        ("self-alias", 400),
        ("reserved-alias", 400),
        ("no-alias-role", 403),
        ("who", 403),
        ("guest-owner", 400),
        ("bad-org-owner", 400),
        ("missing-owner", 400),
        ("foreign-org-owner", 403),
        ("editor-transfer", 403),
    ],
)
def test_modify_link_validation(subjects, kind, status):
    seed_orgs(subjects)
    changes, body = {}, {}
    if kind == "self-alias":
        body["alias"] = "link-alias"
    if kind == "reserved-alias":
        body["alias"] = "health"
    if kind == "no-alias-role":
        body["alias"] = "new-alias"
    if kind == "who":
        changes["alias"] = "who-protected"
        body["title"] = "Denied"
    if kind == "guest-owner":
        _client, db = subjects
        db.users.insert_one({"netid": "DEV_TARGET_GUEST", "roles": [{"role": "guest"}]})
        body["owner"] = {"type": "netid", "_id": "DEV_TARGET_GUEST"}
    if kind == "bad-org-owner":
        body["owner"] = {"type": "org", "_id": "bad"}
    if kind == "missing-owner":
        body["owner"] = {"type": "netid", "_id": "missing-ldap"}
    if kind == "foreign-org-owner":
        body["owner"] = {"type": "org", "_id": str(OTHER)}
    if kind == "editor-transfer":
        changes.update(owner={"type": "netid", "_id": "other"}, editors=[{"type": "netid", "_id": "DEV_USER"}])
        body["owner"] = {"type": "netid", "_id": "DEV_NEW_OWNER"}
    seed_link(subjects, **changes)
    # Alias authorization runs before alias lookups, so alias conflicts are only visible to alias-capable roles.
    authenticate(subjects, "admin" if kind in {"self-alias", "reserved-alias"} else "user")
    before = [subjects[1].urls.find_one({"_id": LINK})]
    send(subjects, "PATCH", f"/api/core/link/{LINK}", status, json=body)
    assert all((subjects[1].urls.find_one({"_id": LINK}) == before[0],))


@pytest.mark.parametrize("kind", ["blocked", "malware", "pending"])
def test_modify_link_security_failure(subjects, kind):
    seed_link(subjects)
    authenticate(subjects, "user")
    url = "https://malware.testing.google.test/" if kind == "malware" else "https://bad.example/"
    _client, db = subjects
    if kind == "blocked":
        db.grants.insert_one({"role": "blocked_url", "entity": "bad.example"})
    if kind == "pending":
        db.unsafe_links.insert_one({"long_url": url, "status": "pending"})
    send(subjects, "PATCH", f"/api/core/link/{LINK}", 400 if kind == "blocked" else 403, json={"long_url": url})
    assert all((subjects[1].urls.find_one({"_id": LINK})["long_url"] == "https://example.com/path",))


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        {"title": ""},
        {"title": None},
        {"expiration_time": "invalid"},
        {"long_url": 1},
        {"owner": None},
        {"owner": {}},
        {"owner": {"type": "other", "_id": "alice"}},
        {"owner": {"type": "org", "_id": "bad"}},
        {"owner": {"type": "netid", "_id": "alice", "extra": True}},
        {"deleted": True},
    ],
)
def test_modify_link_schema_before_auth(subjects, body):
    send(
        subjects,
        "PATCH",
        f"/api/core/link/{LINK}",
        400,
        content=json.dumps(body),
        headers={"Content-Type": "application/json"},
    )


def test_modify_link_missing_and_methods(subjects):
    authenticate(subjects, "user")
    send(subjects, "PATCH", f"/api/core/link/{MISSING_LINK}", 404, json={})
    send(subjects, "PATCH", "/api/core/link/bad", 405, json={})
    send(subjects, "OPTIONS", f"/api/core/link/{LINK}", 200)
