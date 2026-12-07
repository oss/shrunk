"""Owner identity is independent of Mongo subdocument key order and metadata."""

import pytest
from tests.helpers import run_database_operation
from shrunk.client.links_async import iter_public_user_links, public_user_links_query


async def public_user_links(db, netid):
    query = await public_user_links_query(db, netid)
    return [row async for row in iter_public_user_links(db, query)]


@pytest.mark.parametrize("kind", ["ordered", "reversed", "extra"])
def test_accessible_owner_identity(db, kind):
    owner = {"type": "netid", "_id": "DEV_OWNER"} if kind == "reversed" else {"_id": "DEV_OWNER", "type": "netid"}
    if kind == "extra":
        owner["note"] = "legacy metadata"
    identifier = db.db.urls.insert_one(
        {
            "owner": owner,
            "alias": "owned",
            "deleted": False,
            "is_tracking_pixel_link": False,
            "title": "Owned",
            "long_url": "https://example.com",
            "timeCreated": None,
        }
    ).inserted_id
    rows = run_database_operation(db, public_user_links, "DEV_OWNER")
    assert [row["_id"] for row in rows] == [identifier]
