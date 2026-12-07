"""Bulk operations compared over HTTP, including real transaction rollback."""

from bson import ObjectId
import pytest
from tests.wire import isolated
from tests.sessions.test_identity_routes_http import authenticate, send
from tests.links.test_link_routes import link_servers, seed_link, LINK, MISSING_LINK  # noqa: F401
from tests.organizations.test_org_routes import seed_orgs, ORG, OTHER

SECOND = ObjectId("665300000000000000000002")
IDS = [str(LINK), str(SECOND)]
ENTRY = {"type": "netid", "_id": "DEV_SHARED"}


@pytest.fixture
def subjects(link_servers):
    with isolated(link_servers) as pair:
        yield pair


def seed_pair(subjects, **changes):
    seed_link(subjects, **changes)
    seed_link(subjects, **{**changes, "_id": SECOND, "alias": "second-link"})


def payload(**changes):
    return {"link_ids": IDS, "entry": ENTRY, "acl": "editors", "action": "add", **changes}


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_bulk_acl_permissions(subjects, actor):
    seed_pair(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 204 if actor in ("user", "admin") else 403
    reply = send(subjects, "POST", "/api/core/link/acl_bulk", status, json=payload())[0]
    if status == 403 and actor != "blacklisted":
        assert reply.json() == {"errors": ["Unable to share one or more links."], "failed_ids": IDS}
    _client, db = subjects
    assert all(doc["editors"] == doc["viewers"] == ([ENTRY] if status == 204 else []) for doc in db.urls.find())


@pytest.mark.parametrize("kind", ["mixed-permission", "missing", "deleted", "malformed"])
def test_bulk_acl_partial_validation_is_atomic(subjects, kind):
    seed_pair(subjects)
    _client, db = subjects
    if kind == "mixed-permission":
        db.urls.update_one({"_id": SECOND}, {"$set": {"owner": {"type": "netid", "_id": "other"}}})
    if kind == "deleted":
        db.urls.update_one({"_id": SECOND}, {"$set": {"deleted": True}})
    authenticate(subjects, "user")
    ids = [str(LINK), str(MISSING_LINK)] if kind == "missing" else [str(LINK), "bad"] if kind == "malformed" else IDS
    before = [list(subjects[1].urls.find())]
    reply = send(subjects, "POST", "/api/core/link/acl_bulk", 403, json=payload(link_ids=ids))[0]
    assert reply.json() == {"errors": ["Unable to share one or more links."], "failed_ids": [ids[1]]}
    assert all((list(subjects[1].urls.find()) == before[0],))


@pytest.mark.parametrize(
    "kind", ["org-member", "guest", "editor", "viewer-only", "org-entry", "deleted-org-entry", "owner-no-op"]
)
def test_bulk_acl_membership_and_targets(subjects, kind):
    seed_orgs(subjects)
    changes, entry = {}, ENTRY
    if kind in ("org-member", "guest"):
        changes["owner"] = {"type": "org", "_id": ORG}
    if kind in ("editor", "viewer-only"):
        changes["owner"] = {"type": "netid", "_id": "other"}
        changes["editors" if kind == "editor" else "viewers"] = [{"type": "netid", "_id": "DEV_USER"}]
    if kind in ("org-entry", "deleted-org-entry"):
        entry = {"type": "org", "_id": str(OTHER)}
        if kind == "deleted-org-entry":
            _client, db = subjects
            db.organizations.update_one({"_id": OTHER}, {"$set": {"deleted": True}})
    if kind == "owner-no-op":
        entry = {"type": "netid", "_id": "DEV_USER"}
    seed_pair(subjects, **changes)
    authenticate(subjects, "guest" if kind == "guest" else "user")
    status = 403 if kind == "viewer-only" else 400 if kind == "deleted-org-entry" else 204
    send(subjects, "POST", "/api/core/link/acl_bulk", status, json=payload(entry=entry))
    if kind == "owner-no-op":
        assert all(doc["editors"] == doc["viewers"] == [] for doc in subjects[1].urls.find())


@pytest.mark.parametrize(
    "changes",
    [{"link_ids": []}, {"link_ids": [str(LINK), str(LINK)]}, {"entry": {}}, {"acl": "invalid"}, {"action": "invalid"}],
)
def test_bulk_acl_schema_before_auth(subjects, changes):
    send(subjects, "POST", "/api/core/link/acl_bulk", 400, json=payload(**changes))


def test_bulk_acl_write_failure_rolls_back(subjects):
    seed_pair(subjects)
    authenticate(subjects, "user")
    _client, db = subjects
    db.command(
        {
            "collMod": "urls",
            "validator": {"$or": [{"_id": {"$ne": SECOND}}, {"editors": {"$size": 0}}]},
            "validationLevel": "strict",
            "validationAction": "error",
        }
    )
    try:
        send(subjects, "POST", "/api/core/link/acl_bulk", 500, json=payload())
        assert all(doc["editors"] == doc["viewers"] == [] for doc in subjects[1].urls.find())
    finally:
        _client, db = subjects
        db.command({"collMod": "urls", "validator": {}})


def test_bulk_acl_repeated_remove_and_methods(subjects):
    seed_pair(subjects)
    authenticate(subjects, "user")
    send(subjects, "POST", "/api/core/link/acl_bulk", 204, json=payload())
    send(subjects, "POST", "/api/core/link/acl_bulk", 204, json=payload())
    send(subjects, "POST", "/api/core/link/acl_bulk", 204, json=payload(acl="viewers", action="remove"))
    assert all(doc["editors"] == doc["viewers"] == [] for doc in subjects[1].urls.find())
    send(subjects, "OPTIONS", "/api/core/link/acl_bulk", 200)
    send(subjects, "GET", "/api/core/link/acl_bulk", 405)


TRANSFER = "/api/core/link/transfer_bulk"
NEW_OWNER = {"type": "netid", "_id": "DEV_SHARED"}


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_bulk_transfer_permissions(subjects, actor):
    seed_pair(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 204 if actor in ("user", "admin") else 403
    send(subjects, "POST", TRANSFER, status, json={"link_ids": IDS, "owner": NEW_OWNER})
    _client, db = subjects
    for doc in db.urls.find():
        assert doc["owner"] == (NEW_OWNER if status == 204 else {"type": "netid", "_id": "DEV_USER"})
        history = doc.get("ownership_transfer_history", [])
        assert len(history) == (1 if status == 204 else 0)
        if history:
            assert history[0]["from"] == {"type": "netid", "_id": "DEV_USER"}
            assert history[0]["to"] == NEW_OWNER


@pytest.mark.parametrize(
    ("actor", "status"), [("user", 204), ("guest", 204), ("facstaff", 204), ("admin", 204), ("power", 204)]
)
@pytest.mark.parametrize("bulk", [False, True])
def test_org_owned_transfer_requires_membership(subjects, actor, status, bulk):
    seed_orgs(subjects)
    seed_pair(subjects, owner={"type": "org", "_id": ORG})
    authenticate(subjects, actor)
    before = list(subjects[1].urls.find())
    if bulk:
        send(subjects, "POST", TRANSFER, status, json={"link_ids": IDS, "owner": NEW_OWNER})
    else:
        send(subjects, "PATCH", f"/api/core/link/{LINK}", status, json={"owner": NEW_OWNER})
    after = list(subjects[1].urls.find())
    if status == 403:
        assert after == before
    else:
        assert after[0]["owner"] == NEW_OWNER
        assert len(after[0]["ownership_transfer_history"]) == 1
        assert after[1]["owner"] == (NEW_OWNER if bulk else before[1]["owner"])


@pytest.mark.parametrize("kind", ["mixed-permission", "missing", "deleted", "malformed"])
def test_bulk_transfer_partial_validation_is_atomic(subjects, kind):
    seed_pair(subjects)
    _client, db = subjects
    if kind == "mixed-permission":
        db.urls.update_one({"_id": SECOND}, {"$set": {"owner": {"type": "netid", "_id": "other"}}})
    if kind == "deleted":
        db.urls.update_one({"_id": SECOND}, {"$set": {"deleted": True}})
    authenticate(subjects, "user")
    ids = [str(LINK), str(MISSING_LINK)] if kind == "missing" else [str(LINK), "bad"] if kind == "malformed" else IDS
    before = [list(subjects[1].urls.find())]
    reply = send(subjects, "POST", TRANSFER, 403, json={"link_ids": ids, "owner": NEW_OWNER})[0]
    assert reply.json() == {"errors": ["Unable to transfer one or more links."], "failed_ids": [ids[1]]}
    assert all((list(subjects[1].urls.find()) == before[0],))


@pytest.mark.parametrize(
    "kind",
    [
        "org-member",
        "guest",
        "org-owner",
        "editor-only",
        "org-target",
        "unavailable-org",
        "deleted-org",
        "bad-org",
        "guest-target",
        "bad-netid",
        "same-owner",
    ],
)
def test_bulk_transfer_owners_and_memberships(subjects, kind):
    seed_orgs(subjects)
    changes, owner, actor, status = {}, NEW_OWNER, "user", 204
    if kind in ("org-member", "guest", "org-owner"):
        changes["owner"] = {"type": "org", "_id": ORG}
    if kind == "org-owner":
        actor = "facstaff"
    if kind == "guest":
        actor = "guest"
    if kind == "editor-only":
        changes = {"owner": {"type": "netid", "_id": "other"}, "editors": [{"type": "netid", "_id": "DEV_USER"}]}
        status = 403
    if kind == "org-target":
        owner = {"type": "org", "_id": str(ORG)}
        changes = {"editors": [{"type": "org", "_id": ORG}], "viewers": [{"type": "org", "_id": ORG}]}
    if kind in ("unavailable-org", "deleted-org", "bad-org"):
        owner = {"type": "org", "_id": "bad" if kind == "bad-org" else str(OTHER)}
        status = 403 if kind == "unavailable-org" else 400
        if kind == "deleted-org":
            actor = "admin"
            _client, db = subjects
            db.organizations.update_one({"_id": OTHER}, {"$set": {"deleted": True}})
    if kind in ("guest-target", "bad-netid"):
        owner = {"type": "netid", "_id": "DEV_GUEST" if kind == "guest-target" else "!"}
        status = 400
        if kind == "guest-target":
            _client, db = subjects
            db.users.insert_one({"netid": "DEV_GUEST", "roles": [{"role": "guest"}]})
    if kind == "same-owner":
        owner = {"type": "netid", "_id": "DEV_USER"}
    seed_pair(subjects, **changes)
    authenticate(subjects, actor)
    before = list(subjects[1].urls.find())
    send(subjects, "POST", TRANSFER, status, json={"link_ids": IDS, "owner": owner})
    if status != 204:
        assert list(subjects[1].urls.find()) == before
    if status == 204:
        _client, db = subjects
        docs = list(db.urls.find())
        assert (
            docs[0]["ownership_transfer_history"][0]["timestamp"]
            == docs[1]["ownership_transfer_history"][0]["timestamp"]
        )
        for doc in docs:
            target = {**owner, "_id": ObjectId(owner["_id"])} if owner["type"] == "org" else owner
            assert doc["owner"] == target
            assert target not in doc["editors"]
            assert target not in doc["viewers"]
            if kind in ("org-member", "guest", "org-owner"):
                assert {"type": "org", "_id": ORG} in doc["editors"]
                assert {"type": "org", "_id": ORG} in doc["viewers"]


@pytest.mark.parametrize(
    "body",
    [
        {"link_ids": [], "owner": NEW_OWNER},
        {"link_ids": IDS},
        {"link_ids": IDS, "owner": {}},
        {"link_ids": [str(LINK), str(LINK)], "owner": NEW_OWNER},
    ],
)
def test_bulk_transfer_schema_before_auth(subjects, body):
    send(subjects, "POST", TRANSFER, 400, json=body)


def test_bulk_transfer_failure_rolls_back_history_and_acl(subjects):
    seed_pair(subjects, owner={"type": "org", "_id": ORG})
    seed_orgs(subjects)
    authenticate(subjects, "facstaff")
    before = [list(subjects[1].urls.find())]
    _client, db = subjects
    db.command(
        {
            "collMod": "urls",
            "validator": {"$or": [{"_id": {"$ne": SECOND}}, {"owner.type": "org"}]},
            "validationLevel": "strict",
            "validationAction": "error",
        }
    )
    try:
        send(subjects, "POST", TRANSFER, 500, json={"link_ids": IDS, "owner": NEW_OWNER})
        assert all((list(subjects[1].urls.find()) == before[0],))
    finally:
        _client, db = subjects
        db.command({"collMod": "urls", "validator": {}})
    send(subjects, "OPTIONS", TRANSFER, 200)
    send(subjects, "GET", TRANSFER, 405)


DELETE = "/api/core/link/delete_bulk"


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_bulk_delete_permissions(subjects, actor):
    seed_pair(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 204 if actor in ("user", "admin") else 403
    send(subjects, "POST", DELETE, status, json={"link_ids": IDS})
    _client, db = subjects
    docs = list(db.urls.find())
    assert all(doc["deleted"] == (status == 204) for doc in docs)
    if status == 204:
        assert docs[0]["deleted_time"] == docs[1]["deleted_time"]
        assert all(doc["deleted_by"] == ("DEV_ADMIN" if actor == "admin" else "DEV_USER") for doc in docs)


@pytest.mark.parametrize("kind", ["mixed-permission", "missing", "deleted", "malformed"])
def test_bulk_delete_partial_validation_is_atomic(subjects, kind):
    seed_pair(subjects)
    _client, db = subjects
    if kind == "mixed-permission":
        db.urls.update_one({"_id": SECOND}, {"$set": {"owner": {"type": "netid", "_id": "other"}}})
    if kind == "deleted":
        db.urls.update_one({"_id": SECOND}, {"$set": {"deleted": True}})
    authenticate(subjects, "user")
    ids = [str(LINK), str(MISSING_LINK)] if kind == "missing" else [str(LINK), "bad"] if kind == "malformed" else IDS
    before = [list(subjects[1].urls.find())]
    reply = send(subjects, "POST", DELETE, 403, json={"link_ids": ids})[0]
    assert reply.json() == {"errors": ["Unable to delete one or more links."], "failed_ids": [ids[1]]}
    assert all((list(subjects[1].urls.find()) == before[0],))


@pytest.mark.parametrize("kind", ["org-admin", "org-member", "org-guest", "editor", "viewer", "reserved"])
def test_bulk_delete_owner_policy(subjects, kind):
    seed_orgs(subjects)
    changes, actor, status = {}, "user", 403
    if kind.startswith("org-"):
        changes["owner"] = {"type": "org", "_id": ORG}
        actor = "facstaff" if kind == "org-admin" else "guest" if kind == "org-guest" else "user"
        status = 204 if kind == "org-admin" else 403
    if kind in ("editor", "viewer"):
        changes = {
            "owner": {"type": "netid", "_id": "other"},
            "editors" if kind == "editor" else "viewers": [{"type": "netid", "_id": "DEV_USER"}],
        }
    if kind == "reserved":
        changes["alias"] = "who-protected"
        status = 204
    seed_pair(subjects, **changes)
    authenticate(subjects, actor)
    send(subjects, "POST", DELETE, status, json={"link_ids": IDS})
    assert all(doc["deleted"] == (status == 204) for doc in subjects[1].urls.find())


@pytest.mark.parametrize(
    "body", [{"link_ids": []}, {}, {"link_ids": [str(LINK), str(LINK)]}, {"link_ids": IDS, "extra": True}]
)
def test_bulk_delete_schema_before_auth(subjects, body):
    send(subjects, "POST", DELETE, 400, json=body)


def test_bulk_delete_write_failure_rolls_back(subjects):
    seed_pair(subjects)
    authenticate(subjects, "user")
    before = [list(subjects[1].urls.find())]
    _client, db = subjects
    db.command(
        {
            "collMod": "urls",
            "validator": {"$or": [{"_id": {"$ne": SECOND}}, {"deleted": False}]},
            "validationLevel": "strict",
            "validationAction": "error",
        }
    )
    try:
        send(subjects, "POST", DELETE, 500, json={"link_ids": IDS})
        assert all((list(subjects[1].urls.find()) == before[0],))
    finally:
        _client, db = subjects
        db.command({"collMod": "urls", "validator": {}})
    send(subjects, "OPTIONS", DELETE, 200)
    send(subjects, "GET", DELETE, 405)


def test_bulk_delete_preserves_related_records(subjects):
    seed_pair(subjects)
    _client, db = subjects
    db.visits.insert_one({"link_id": LINK})
    db.access_requests.insert_one({"link_id": LINK, "token": b"1" * 16})
    authenticate(subjects, "user")
    send(subjects, "POST", DELETE, 204, json={"link_ids": IDS})
    send(subjects, "POST", DELETE, 403, json={"link_ids": IDS})
    _client, db = subjects
    assert db.visits.count_documents({"link_id": LINK}) == 1
    assert db.access_requests.count_documents({"link_id": LINK}) == 1
