"""Review operations preserve corrected state transitions over real HTTP."""

from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
from bson import ObjectId
import pytest
from tests.wire import BACKEND, isolated
from tests.wire import servers
from tests.sessions.test_identity_routes_http import authenticate, send

LINK = ObjectId("665700000000000000000011")
OPERATIONS = ["reject", "promote"]


@pytest.fixture(scope="module")
def review_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("review-servers"),
    ) as pair:
        yield pair


@pytest.fixture
def subjects(review_servers):
    with isolated(review_servers) as pair:
        yield pair


def seed_review(subjects, **changes):
    document = {
        "_id": LINK,
        "status": "pending",
        "title": "Review",
        "alias": "who-Review.png",
        "long_url": "https://example.com/review",
        "timeCreated": datetime(2026, 1, 1, tzinfo=timezone.utc),
        "visits": 0,
        "unique_visits": 0,
        "deleted": False,
        "creator_ip": "192.0.2.1",
        "expiration_time": None,
        "owner": {"type": "netid", "_id": "DEV_USER"},
        "domain": "custom.example",
        "viewers": [],
        "editors": [],
        "created_using_api": True,
        "is_tracking_pixel_link": True,
        "netid_of_last_modifier": None,
        "is_trackingpixel_legacy_endpoint": True,
        "origin_metadata": {"retain": True},
    }
    document.update(changes)
    _, db = subjects
    db.unsafe_links.insert_one(document.copy())


def review_path(operation, identifier=LINK):
    return f"/api/core/security/{operation}/{identifier}"


@pytest.mark.parametrize("operation", OPERATIONS)
@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_review_permissions(subjects, operation, actor):
    seed_review(subjects)
    authenticate(subjects, actor)
    send(
        subjects,
        "PATCH",
        review_path(operation),
        401 if actor is None else 200 if actor == "admin" else 403,
        dynamic_fields=("_id",) if operation == "promote" and actor == "admin" else (),
    )
    _, db = subjects
    expected = ("approved" if operation == "promote" else "denied") if actor == "admin" else "pending"
    assert db.unsafe_links.find_one({"_id": LINK})["status"] == expected


@pytest.mark.parametrize("operation", OPERATIONS)
@pytest.mark.parametrize("state", ["pending", "approved", "denied", "deleted", "missing"])
def test_review_states(subjects, operation, state):
    if state != "missing":
        seed_review(subjects, status=state)
    authenticate(subjects, "admin")
    before = [subjects[1].unsafe_links.find_one({"_id": LINK})]
    status = 404 if state == "missing" else 200 if state == "pending" else 409
    send(
        subjects,
        "PATCH",
        review_path(operation) + "?ignored=1",
        status,
        content="{",
        dynamic_fields=("_id",) if operation == "promote" and status == 200 else (),
    )
    after = [subjects[1].unsafe_links.find_one({"_id": LINK})]
    if status != 200:
        assert after == before
    else:
        for row, original in zip(after, before):
            history = row.pop("security_update_history")
            assert len(history) == 1
            assert isinstance(history[0].pop("timestamp"), datetime)
            assert history[0] == {
                "status_changed_from": "pending",
                "status_changed_to": "approved" if operation == "promote" else "denied",
                "netid_of_modifier": "DEV_ADMIN",
            }
            expected = {**original, "status": "approved" if operation == "promote" else "denied"}
            assert row == expected
        send(subjects, "PATCH", review_path(operation), 409)
    _, db = subjects
    assert db.mail_events.count_documents({}) == 0


@pytest.mark.parametrize("operation", OPERATIONS)
def test_review_methods_and_missing_auth_order(subjects, operation):
    path = review_path(operation)
    send(subjects, "PATCH", path, 401)
    send(subjects, "PATCH", review_path(operation, "invalid"), 404)
    send(subjects, "OPTIONS", path, 200)
    send(subjects, "GET", path, 405)
    send(subjects, "HEAD", path, 405)
    send(subjects, "POST", path, 405)
    send(subjects, "PATCH", path + "/", 404)


@pytest.mark.parametrize("operation", OPERATIONS)
def test_concurrent_review_requests_have_one_winner(subjects, operation):
    seed_review(subjects)
    authenticate(subjects, "admin")
    client, db = subjects
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda _: client.patch(review_path(operation)), range(2)))
    assert sorted(response.status_code for response in replies) == [200, 409]
    assert len(db.unsafe_links.find_one({"_id": LINK})["security_update_history"]) == 1
    assert db.urls.count_documents({}) == (operation == "promote")


@pytest.mark.parametrize("kind", ["pixel", "ordinary", "legacy", "api-org", "super-org", "acl"])
def test_promotion_preserves_final_alias_and_creation_metadata(subjects, kind):
    from tests.organizations.test_org_routes import seed_orgs, ORG, OTHER

    seed_orgs(subjects)
    changes = {}
    if kind == "ordinary":
        changes.update(is_tracking_pixel_link=False, created_using_api=False, alias="Review-Alias")
    elif kind == "api-org":
        changes.update(owner={"type": "org", "_id": ORG}, alias="MainOrg-Review", is_tracking_pixel_link=False)
    elif kind == "super-org":
        changes.update(owner={"type": "org", "_id": ORG})
    elif kind == "acl":
        changes.update(editors=[{"type": "org", "_id": OTHER}], viewers=[{"type": "netid", "_id": "DEV_FACSTAFF"}])
    seed_review(subjects, **changes)
    if kind == "legacy":
        _, db = subjects
        db.unsafe_links.update_one(
            {"_id": LINK},
            {
                "$unset": {
                    "domain": 1,
                    "is_tracking_pixel_link": 1,
                    "is_trackingpixel_legacy_endpoint": 1,
                    "created_using_api": 1,
                }
            },
        )
    authenticate(subjects, "admin")
    before = [subjects[1].unsafe_links.find_one({"_id": LINK})]
    replies = send(subjects, "PATCH", review_path("promote"), 200, dynamic_fields=("_id",))
    response, (_, db), original = (replies[0], subjects, before[0])
    identifier = ObjectId(response.json()["_id"])
    assert identifier != LINK
    created = db.urls.find_one({"_id": identifier})
    assert created is not None
    for field in original.keys() - {"_id", "status", "netid_of_last_modifier", "security_update_history"}:
        assert created[field] == original[field]
    assert not ({"status", "netid_of_last_modifier", "security_update_history"} & created.keys())
    assert db.urls.count_documents({}) == 1
    assert db.unsafe_links.find_one({"_id": LINK})["status"] == "approved"
    if kind == "legacy":
        assert created["domain"] == ""
        assert created["is_tracking_pixel_link"] is False
        assert created["created_using_api"] is False


@pytest.mark.parametrize("stage", ["insert", "metadata", "collision"])
def test_failed_promotion_rolls_back_all_writes(subjects, stage):
    seed_review(subjects)
    authenticate(subjects, "admin")
    before = [subjects[1].unsafe_links.find_one({"_id": LINK})]
    _, db = subjects
    if stage == "collision":
        db.urls.insert_one({"alias": "who-Review.png", "deleted": False, "is_tracking_pixel_link": False})
    else:
        validator = {"title": {"$ne": "Review"}} if stage == "insert" else {"origin_metadata": {"$exists": False}}
        db.command({"collMod": "urls", "validator": validator})
    urls_before = [list(subjects[1].urls.find())]
    try:
        send(subjects, "PATCH", review_path("promote"), 409 if stage == "collision" else 500)
        assert [subjects[1].unsafe_links.find_one({"_id": LINK})] == before
        assert [list(subjects[1].urls.find())] == urls_before
    finally:
        _, db = subjects
        db.command({"collMod": "urls", "validator": {}})


@pytest.mark.parametrize("failure", ["alias", "destination"])
def test_approval_validation_preserves_pending_review(subjects, failure):
    seed_review(subjects)
    client, db = subjects
    if failure == "alias":
        db.urls.insert_one({"alias": "who-Review.png", "deleted": False, "is_tracking_pixel_link": True})
    else:
        db.grants.insert_one({"role": "blocked_url", "entity": "example.com"})
    before = db.unsafe_links.find_one({"_id": LINK})
    authenticate(subjects, "admin")
    response = client.patch(review_path("promote"))
    assert response.status_code == (409 if failure == "alias" else 400)
    assert response.json()["error"]["code"] == ("ALIAS_UNAVAILABLE" if failure == "alias" else "INVALID_LONG_URL")
    assert db.unsafe_links.find_one({"_id": LINK}) == before
