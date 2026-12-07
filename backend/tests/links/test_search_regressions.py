"""Search permission and filter regressions."""

from datetime import datetime, timezone
import pytest
import asyncio
from pymongo import AsyncMongoClient
from shrunk.client.search_async import search_links
from tests.helpers import search_document, search_query


def search(db, netid, query):
    async def run():
        async with AsyncMongoClient(**db.settings.mongo_options()) as connection:
            return await search_links(connection[db.db.name], netid, query, False)

    return asyncio.run(run())


@pytest.mark.parametrize("field", [None, "title", "alias", "url"])
def test_shared_only_search_permissions_and_common_filters(db, field):
    private = db.db.urls.insert_one(search_document("private")).inserted_id
    shared = db.db.urls.insert_one(search_document("shared", [{"type": "netid", "_id": "DEV_ALICE"}])).inserted_id
    changes = {field: "no-match"} if field else {}
    result = search(db, "DEV_ALICE", search_query(**changes))
    assert private not in [row["_id"] for row in result["results"]]
    assert result["count"] == (0 if field else 1)
    assert [row["_id"] for row in result["results"]] == ([] if field else [shared])


def test_mixed_search_applies_filters_before_counting_and_pagination(db):
    own = db.db.urls.insert_one(
        search_document("own", owner={"type": "netid", "_id": "DEV_ALICE"}, title="Wanted")
    ).inserted_id
    db.db.urls.insert_one(search_document("shared-mismatch", [{"type": "netid", "_id": "DEV_ALICE"}]))
    db.db.urls.insert_one(search_document("private", title="Wanted"))
    query = search_query(set=[{"set": "user"}, {"set": "shared"}], title="Wanted", pagination={"skip": 0, "limit": 1})
    result = search(db, "DEV_ALICE", query)
    assert result["count"] == 1
    assert [row["_id"] for row in result["results"]] == [own]
    query["pagination"]["skip"] = 1
    assert search(db, "DEV_ALICE", query) == {"count": 1, "results": []}


def test_shared_search_excludes_deleted_memberships_and_restricted_data(db):
    active = db.db.organizations.insert_one(
        {"name": "Active", "deleted": False, "members": [{"netid": "DEV_ALICE", "role": "member"}]}
    ).inserted_id
    deleted = db.db.organizations.insert_one(
        {"name": "Deleted", "deleted": True, "members": [{"netid": "DEV_ALICE", "role": "member"}]}
    ).inserted_id
    allowed = db.db.urls.insert_one(search_document("active-share", [{"type": "org", "_id": active}])).inserted_id
    db.db.urls.insert_many(
        [
            search_document("deleted-membership", [{"type": "org", "_id": deleted}]),
            search_document("who-restricted", [{"type": "netid", "_id": "DEV_ALICE"}]),
            search_document(
                "expired",
                [{"type": "netid", "_id": "DEV_ALICE"}],
                expiration_time=datetime(2020, 1, 1, tzinfo=timezone.utc),
            ),
            search_document("pixel", [{"type": "netid", "_id": "DEV_ALICE"}], is_tracking_pixel_link=True),
        ]
    )
    result = search(db, "DEV_ALICE", search_query())
    assert result["count"] == 1
    assert [row["_id"] for row in result["results"]] == [allowed]


def test_guest_without_organization_is_denied_instead_of_crashing(client, db):
    assert client.post("/api/core/devlogins/guest").status_code == 200
    response = client.post("/api/core/search", json=search_query(set=[{"set": "user"}]))
    assert response.status_code == 403
