"""Public visit reads enforce actual ownership before applying legacy filters."""

from datetime import datetime
from bson import ObjectId
import pytest
from tests.wire import BACKEND, isolated
from tests.wire import servers
from tests.organizations.test_token_routes import token_hash, TOKEN, seed_token  # noqa: F401
from tests.sessions.test_identity_routes_http import send
from tests.links.test_link_routes import seed_link, LINK
from tests.organizations.test_org_routes import seed_orgs, ORG, OTHER

PATH = f"/api/v1/links/{ORG}/{LINK}/visits"


@pytest.fixture(scope="module")
def visit_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("visit-servers"),
    ) as pair:
        yield pair


@pytest.fixture
def subjects(visit_servers):
    with isolated(visit_servers) as pair:
        yield pair


def seed_visits(subjects, **changes):
    seed_orgs(subjects)
    seed_link(subjects, owner={"type": "org", "_id": ORG}, **changes)
    _, db = subjects
    db.visits.insert_many(
        [
            {
                "_id": ObjectId(f"66540000000000000000000{i}"),
                "link_id": LINK,
                "alias": "seeded",
                "mid": mid,
                "uid": uid,
                "time": datetime(2026, 1, 1),
                "source_ip": "192.0.2.1",
                "extra": {"private": True},
            }
            for i, (mid, uid) in enumerate([("mail-a", "user-a"), ("mail-a", "user-b"), ("mail-b", "user-a"), ("", "")])
        ]
    )
    db.visits.insert_one(
        {
            "_id": ObjectId("665400000000000000000099"),
            "link_id": ObjectId("665300000000000000000099"),
            "mid": "mail-a",
            "uid": "user-a",
        }
    )


def test_visit_response_streams_all_batches_with_existing_shape(subjects, token_hash):
    seed_visits(subjects)
    seed_token(subjects, token_hash, permissions=["read:links"])
    _client, db = subjects
    db.visits.insert_many(
        {
            "link_id": LINK,
            "alias": "seeded",
            "source_ip": "192.0.2.2",
            "time": datetime(2026, 1, 1),
            "mid": f"batch-{index}",
        }
        for index in range(600)
    )
    response = send(subjects, "POST", PATH, 200, headers={"Authorization": "Bearer " + TOKEN}, json={})[0]
    visits = response.json()["visits"]
    assert len(visits) == 604
    # Anonymized projection: no source IP and no fields outside it.
    assert all("source_ip" not in row and "ip" not in row and "extra" not in row for row in visits)
    assert all(row["visitor_id"] for row in visits)
    assert {row["mid"] for row in visits if row.get("mid", "").startswith("batch-")} == {
        f"batch-{index}" for index in range(600)
    }


@pytest.mark.parametrize(
    "kind",
    ["missing", "invalid", "permission", "org", "wrong-token", "super", "wrong-owner", "netid-link", "missing-link"],
)
def test_visit_auth(subjects, token_hash, kind):
    seed_visits(subjects)
    seed_token(
        subjects,
        token_hash,
        permissions=["update:links"] if kind == "permission" else ["read:links"],
        owner={"type": "netid", "_id": "DEV_USER"}
        if kind == "super"
        else {"type": "org", "_id": OTHER if kind == "wrong-token" else ORG},
    )
    _, db = subjects
    if kind == "super":
        db.users.insert_one({"netid": "DEV_USER", "roles": [{"role": "admin"}]})
    if kind == "wrong-owner":
        db.urls.update_one({"_id": LINK}, {"$set": {"owner": {"type": "org", "_id": OTHER}}})
    elif kind == "netid-link":
        db.urls.update_one({"_id": LINK}, {"$set": {"owner": {"type": "netid", "_id": "DEV_USER"}}})
    elif kind == "missing-link":
        db.urls.delete_one({"_id": LINK})
    headers = (
        {} if kind == "missing" else {"Authorization": "Bearer invalid" if kind == "invalid" else "Bearer " + TOKEN}
    )
    status = (
        401
        if kind in ("missing", "invalid")
        else 404
        if kind == "missing-link"
        else 403
        if kind in ("permission", "wrong-token", "wrong-owner", "netid-link")
        else 200
    )
    reply = send(subjects, "POST", PATH, status, headers=headers, json={})[0]
    if status == 200:
        assert len(reply.json()["visits"]) == 4
    else:
        assert "visits" not in reply.json()


@pytest.mark.parametrize(
    ("body", "count"),
    [
        ({}, 4),
        ({"mid": "mail-a"}, 2),
        ({"uid": "user-a"}, 2),
        ({"mid": "mail-a", "uid": "user-a"}, 1),
        ({"mid": ["mail-a", "mail-b"]}, 3),
        ({"uid": ["user-a", "user-b"]}, 3),
        ({"mid": ["mail-a"], "uid": ["user-b"]}, 1),
        ({"mid": []}, 0),
        ({"uid": []}, 0),
        ({"mid": ""}, 1),
        ({"uid": ""}, 1),
        ({"mid": None, "uid": None}, 4),
    ],
)
def test_visit_filters(subjects, token_hash, body, count):
    seed_visits(subjects)
    seed_token(subjects, token_hash, permissions=["read:links"])
    replies = send(subjects, "POST", PATH, 200, headers={"Authorization": "Bearer " + TOKEN}, json=body)
    assert len(replies[0].json()["visits"]) == count
    _, db = subjects
    assert db.visits.count_documents({}) == 5
    assert db.urls.find_one({"_id": LINK})["visits"] == 5


def test_visit_filter_rejects_non_string(subjects, token_hash):
    seed_visits(subjects)
    seed_token(subjects, token_hash, permissions=["read:links"])
    send(subjects, "POST", PATH, 400, headers={"Authorization": "Bearer " + TOKEN}, json={"mid": 12})


@pytest.mark.parametrize("body", [{"unexpected": True}, {"mid": {"$ne": None}}, {"uid": {"$regex": "x"}}])
def test_visit_filter_rejects_unknown_fields_and_operators(subjects, token_hash, body):
    seed_visits(subjects)
    seed_token(subjects, token_hash, permissions=["read:links"])
    send(subjects, "POST", PATH, 400, headers={"Authorization": "Bearer " + TOKEN}, json=body)


@pytest.mark.parametrize(
    ("content", "status"), [("", 200), ("{", 200), ("null", 200), ("[]", 400), ("1", 400), ('"text"', 400)]
)
def test_visit_body_fallback(subjects, token_hash, content, status):
    seed_visits(subjects)
    seed_token(subjects, token_hash, permissions=["read:links"])
    send(
        subjects,
        "POST",
        PATH,
        status,
        headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"},
        content=content,
    )


@pytest.mark.parametrize("changes", [{"deleted": True}, {"is_tracking_pixel_link": True}])
def test_visits_preserve_deleted_and_pixel_access(subjects, token_hash, changes):
    seed_visits(subjects, **changes)
    seed_token(subjects, token_hash, permissions=["read:links"])
    send(subjects, "POST", PATH, 200, headers={"Authorization": "Bearer " + TOKEN})


def test_visit_methods(subjects, token_hash):
    seed_visits(subjects)
    seed_token(subjects, token_hash, permissions=["read:links"])
    headers = {"Authorization": "Bearer " + TOKEN}
    send(subjects, "GET", PATH, 405, headers=headers)
    send(subjects, "HEAD", PATH, 405, headers=headers)
    send(subjects, "OPTIONS", PATH, 200)
    send(subjects, "POST", PATH.replace(str(LINK), "invalid"), 404, headers=headers)
    send(subjects, "POST", PATH, 401, content="[]", headers={"Content-Type": "application/json"})


@pytest.mark.parametrize(
    ("content_type", "count"), [("text/plain", 4), ("application/json", 2), ("application/vnd.test+json", 2)]
)
def test_visit_content_type(subjects, token_hash, content_type, count):
    seed_visits(subjects)
    seed_token(subjects, token_hash, permissions=["read:links"])
    reply = send(
        subjects,
        "POST",
        PATH,
        200,
        headers={"Authorization": "Bearer " + TOKEN, "Content-Type": content_type},
        content='{"mid":"mail-a"}',
    )[0]
    assert len(reply.json()["visits"]) == count
