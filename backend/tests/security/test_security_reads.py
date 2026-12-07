"""Security read operation HTTP contracts."""

from datetime import datetime, timezone
from bson import ObjectId
import pytest
from tests.wire import BACKEND, isolated
from tests.wire import servers
from tests.sessions.test_identity_routes_http import authenticate, send

LINK = ObjectId("665700000000000000000001")
OPERATIONS = [
    ("pending", "/api/core/security/pending_links"),
    ("count", "/api/core/security/pending_links/count"),
    ("link-status", f"/api/core/security/status/{LINK}"),
]


@pytest.fixture(scope="module")
def security_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("security-servers"),
    ) as pair:
        yield pair


@pytest.fixture
def subjects(security_servers):
    with isolated(security_servers) as pair:
        yield pair


def seed_pending(subjects):
    rows = [
        {
            "_id": ObjectId(f"66570000000000000000000{i + 1}"),
            "title": "Unsafe " + status,
            "status": status,
            "long_url": "https://example.com/" + status,
            "owner": {"type": "netid", "_id": "DEV_USER"},
            "expiration_time": None,
            "timeCreated": datetime(2026, 1, 1, tzinfo=timezone.utc),
            "is_tracking_pixel_link": False,
            "metadata": {"retain": True},
        }
        for i, status in enumerate(["pending", "approved", "denied"])
    ]
    _, db = subjects
    db.unsafe_links.insert_many([row.copy() for row in rows])
    return rows


@pytest.mark.parametrize(("operation", "path"), OPERATIONS)
@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_security_read_permissions(subjects, operation, path, actor):
    seed_pending(subjects)
    authenticate(subjects, actor)
    send(subjects, "GET", path, 401 if actor is None else 200 if actor == "admin" else 403)


@pytest.mark.parametrize(("operation", "path"), OPERATIONS)
@pytest.mark.parametrize("empty", [False, True])
def test_security_read_data_and_methods(subjects, operation, path, empty):
    rows = [] if empty else seed_pending(subjects)
    authenticate(subjects, "admin")
    before = [list(subjects[1].unsafe_links.find())]
    status = 404 if operation == "link-status" and empty else 200
    reply = send(subjects, "GET", path + "?ignored=1", status, content="{")[0]
    if operation == "pending":
        assert len(reply.json()["pendingLinks"]) == (0 if empty else 1)
        if rows:
            assert reply.json()["pendingLinks"][0]["metadata"] == {"retain": True}
    elif operation == "count":
        assert reply.json() == {"pending_links_count": 0 if empty else 1}
    elif operation == "link-status" and not empty:
        assert reply.json() == {"title": "Unsafe pending", "status": "pending"}
    send(subjects, "HEAD", path, status)
    send(subjects, "OPTIONS", path, 200)
    send(subjects, "POST", path, 405)
    send(subjects, "GET", path + "/", 404)
    assert [list(subjects[1].unsafe_links.find())] == before


def test_pending_links_includes_multiple_batches(subjects):
    _, db = subjects
    db.unsafe_links.insert_many(
        {"status": "pending", "title": f"Pending {index}", "metadata": {"index": index}} for index in range(250)
    )
    db.unsafe_links.insert_one({"status": "approved", "title": "Not pending"})
    authenticate(subjects, "admin")
    rows = send(subjects, "GET", "/api/core/security/pending_links", 200)[0].json()["pendingLinks"]
    assert {row["metadata"]["index"] for row in rows} == set(range(250))


@pytest.mark.parametrize("state", ["pending", "approved", "denied"])
def test_security_link_status_states(subjects, state):
    seed_pending(subjects)
    authenticate(subjects, "admin")
    _, db = subjects
    db.unsafe_links.update_one({"_id": LINK}, {"$set": {"status": state}})
    send(subjects, "GET", f"/api/core/security/status/{LINK}", 200, {"title": "Unsafe pending", "status": state})
    send(subjects, "GET", "/api/core/security/status/invalid", 404)
