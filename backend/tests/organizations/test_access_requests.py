"""Access-request listing and resolution compared over real HTTP."""

from datetime import datetime, timezone
from bson import ObjectId
import pytest
from tests.wire import BACKEND, isolated
from tests.wire import servers
from tests.sessions.test_identity_routes_http import authenticate, send
from tests.links.test_link_routes import seed_link, LINK

PATH = "/api/core/request/pending"
TOKEN = bytes.fromhex("1234567890abcdef1234567890abcdef")


@pytest.fixture(scope="module")
def access_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("access-servers"),
    ) as pair:
        yield pair


@pytest.fixture
def subjects(access_servers):
    with isolated(access_servers) as pair:
        yield pair


def seed_requests(subjects, kind="ordinary"):
    if kind == "empty":
        return
    if kind != "orphan":
        changes = (
            {"deleted": True} if kind == "deleted" else {"is_tracking_pixel_link": True} if kind == "pixel" else {}
        )
        if kind == "foreign":
            changes.update(owner={"type": "netid", "_id": "DEV_OTHER"}, editors=[{"type": "netid", "_id": "DEV_USER"}])
        seed_link(subjects, **changes)
    _, db = subjects
    states = (
        ["accepted", "denied", "expired"]
        if kind == "inactive"
        else ["pending", "pending", "denied"]
        if kind == "many"
        else ["pending"]
    )
    for index, state in enumerate(states):
        db.access_requests.insert_one(
            {
                "_id": ObjectId(f"66580000000000000000000{index}"),
                "token": TOKEN if index == 0 else bytes([index]) * 16,
                "link_id": LINK,
                "requesting_netid": "DEV_REQUESTER" + str(index),
                "state": state,
                "created_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
                "resolved_at": None,
            }
        )


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_pending_request_permissions_and_owner_scope(subjects, actor):
    seed_requests(subjects)
    authenticate(subjects, actor)
    reply = send(subjects, "GET", PATH, 401 if actor is None else 403 if actor == "blacklisted" else 200)[0]
    if actor not in (None, "blacklisted"):
        assert len(reply.json()["requests"]) == (1 if actor == "user" else 0)


@pytest.mark.parametrize(
    "kind", ["empty", "ordinary", "many", "inactive", "foreign", "orphan", "pixel", "deleted", "legacy"]
)
def test_pending_request_data(subjects, kind):
    seed_requests(subjects, kind)
    authenticate(subjects, "user")
    before = [list(subjects[1].access_requests.find())]
    reply = send(subjects, "GET", PATH + "?ignored=1", 200, content="{")[0]
    rows = reply.json()["requests"]
    expected = 0 if kind in ("empty", "inactive", "foreign", "orphan") else 2 if kind == "many" else 1
    assert len(rows) == expected
    if rows:
        assert rows[0] == {
            "link_id": str(LINK),
            "title": "Link title",
            "request_token": TOKEN.hex(),
            "requesting_netid": "DEV_REQUESTER0",
            "request_time": "2026-01-01T00:00:00+00:00",
        }
    assert [list(subjects[1].access_requests.find())] == before
    _, db = subjects
    assert db.mail_events.count_documents({}) == 0


def test_pending_request_methods(subjects):
    seed_requests(subjects)
    authenticate(subjects, "user")
    send(subjects, "HEAD", PATH, 200)
    send(subjects, "OPTIONS", PATH, 200)
    send(subjects, "POST", PATH, 405)
    send(subjects, "GET", PATH + "/", 404)


def test_pending_requests_stream_multiple_batches(subjects):
    seed_requests(subjects)
    _client, db = subjects
    db.access_requests.insert_many(
        {
            "token": i.to_bytes(16, "big"),
            "link_id": LINK,
            "requesting_netid": f"DEV_REQUESTER_{i}",
            "state": "pending",
            "created_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
        }
        for i in range(250)
    )
    authenticate(subjects, "user")
    rows = send(subjects, "GET", PATH, 200)[0].json()["requests"]
    assert len(rows) == 251
    assert {row["requesting_netid"] for row in rows} == {"DEV_REQUESTER0", *(f"DEV_REQUESTER_{i}" for i in range(250))}
