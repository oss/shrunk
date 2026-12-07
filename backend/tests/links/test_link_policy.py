"""Shared link permission decisions do not depend on a database client."""

from datetime import datetime, timezone

from bson import ObjectId

from shrunk.client.link_policy import (
    access_request_acl_additions,
    accessible_links_query,
    generate_unique_key,
    link_edit_access_query,
    link_view_access_query,
    may_bulk_edit,
    may_bulk_own,
    pending_access_requests_pipeline,
    public_link_patch_fields,
)


def test_shared_link_permission_policies() -> None:
    org = ObjectId("665200000000000000000201")
    other = ObjectId("665200000000000000000202")
    member_orgs = {org}
    admin_orgs = {org}

    assert may_bulk_edit({"owner": {"type": "netid", "_id": "alice"}}, "alice", member_orgs)
    assert may_bulk_edit({"owner": {"type": "org", "_id": org}}, "bob", member_orgs)
    assert may_bulk_edit(
        {"owner": {"type": "netid", "_id": "bob"}, "editors": [{"type": "org", "_id": org}]},
        "alice",
        member_orgs,
    )
    assert not may_bulk_edit({"owner": {"type": "org", "_id": other}}, "alice", member_orgs)
    assert not may_bulk_edit({"owner": {"type": "org", "_id": "alice"}}, "alice", set())
    assert not may_bulk_edit(
        {
            "owner": {"type": "netid", "_id": "other"},
            "editors": [{"type": "netid", "_id": "bob"}],
        },
        "alice",
        set(),
    )
    assert not may_bulk_edit(
        {
            "owner": {"type": "netid", "_id": "other"},
            "editors": [{"type": "netid", "_id": org}],
        },
        "alice",
        member_orgs,
    )

    link = {"owner": {"type": "org", "_id": org}}
    assert may_bulk_own(link, "alice", admin_orgs)
    assert not may_bulk_own(link, "alice", set())
    assert may_bulk_own({"owner": {"type": "netid", "_id": "alice"}}, "alice", set())
    assert not may_bulk_own({"owner": {"type": "netid", "_id": "bob"}}, "alice", set())
    assert not may_bulk_own({"owner": {"type": "org", "_id": "alice"}}, "alice", set())


def test_shared_alias_generator_keeps_legacy_key_shape() -> None:
    key = generate_unique_key()

    assert 4 <= len(key) <= 8
    assert key.isalnum()
    assert key == key.lower()


def test_shared_link_query_builders_keep_acl_scopes() -> None:
    org = ObjectId()
    assert accessible_links_query("alice", [org]) == {
        "deleted": False,
        "alias": {"$not": {"$regex": "^who-"}},
        "$and": [
            {"$or": [{"is_tracking_pixel_link": False}, {"is_tracking_pixel_link": {"$exists": False}}]},
            {
                "$or": [
                    {"owner._id": "alice", "owner.type": "netid"},
                    {"viewers": {"$elemMatch": {"_id": "alice", "type": "netid"}}},
                    {"editors": {"$elemMatch": {"_id": "alice", "type": "netid"}}},
                    {"owner._id": {"$in": [org]}, "owner.type": "org"},
                    {"viewers": {"$elemMatch": {"_id": {"$in": [org]}, "type": "org"}}},
                    {"editors": {"$elemMatch": {"_id": {"$in": [org]}, "type": "org"}}},
                ]
            },
        ],
    }
    assert pending_access_requests_pipeline("alice") == [
        {"$match": {"owner._id": "alice", "owner.type": "netid"}},
        {"$lookup": {"from": "access_requests", "localField": "_id", "foreignField": "link_id", "as": "request"}},
        {"$unwind": "$request"},
        {"$match": {"request.state": "pending"}},
    ]


def test_shared_link_authorization_queries_match_direct_and_org_acl_scopes() -> None:
    link_id, org_id = ObjectId(), ObjectId()
    assert link_edit_access_query(link_id, "alice", [org_id]) == {
        "_id": link_id,
        "$or": [
            {"owner._id": "alice"},
            {"editors": {"$elemMatch": {"_id": "alice"}}},
            {"editors": {"$elemMatch": {"_id": {"$in": [org_id]}}}},
            {"owner._id": {"$in": [org_id]}},
        ],
    }
    assert link_view_access_query(link_id, "alice", []) == {
        "_id": link_id,
        "$or": [
            {"owner._id": "alice"},
            {"editors": {"$elemMatch": {"_id": "alice"}}},
            {"viewers": {"$elemMatch": {"_id": "alice"}}},
            {"viewers": {"$elemMatch": {"_id": {"$in": []}}}},
            {"owner._id": {"$in": []}},
        ],
    }


def test_shared_access_request_and_public_patch_rules() -> None:
    existing = {"viewers": [{"_id": "alice", "type": "netid"}]}
    assert access_request_acl_additions(existing, "alice") == {"editors": {"_id": "alice", "type": "netid"}}
    assert access_request_acl_additions({}, "alice") == {
        "viewers": {"_id": "alice", "type": "netid"},
        "editors": {"_id": "alice", "type": "netid"},
    }
    assert access_request_acl_additions({"viewers": [{"_id": "alice", "type": "org"}]}, "alice") == {
        "viewers": {"_id": "alice", "type": "netid"},
        "editors": {"_id": "alice", "type": "netid"},
    }
    expiration = datetime(2026, 10, 26, tzinfo=timezone.utc)
    cleared = public_link_patch_fields({"deleted": False, "expiration_time": expiration}, "alice")
    assert cleared == {"deleted": False, "deleted_by": None, "deleted_time": None, "expiration_time": expiration}
    deleted = public_link_patch_fields({"deleted": True}, "alice")
    assert deleted["deleted"] is True
    assert deleted["deleted_by"] == "alice"
    assert deleted["deleted_time"].utcoffset().total_seconds() == 0
