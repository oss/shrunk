"""Link lookup behavior for owners and tracking pixels."""

from bson import ObjectId
import asyncio
from pymongo import AsyncMongoClient
import pytest
from shrunk.client.exceptions import NoSuchObjectException
from shrunk.client import links_async


def lookup(app, db, operation, *args):
    async def native():
        settings = app.state.settings
        async with AsyncMongoClient(**settings.mongo_options()) as connection:
            kwargs = {"settings": settings, "logger": app.state.logger} if operation == "check_link_exists" else {}
            return await getattr(links_async, operation)(connection[db.db.name], *args, **kwargs)

    return asyncio.run(native())


def test_existing_link_lookup_owner_scope(app, db):
    target = ObjectId("665300000000000000000080")
    db.db.organizations.insert_one({"_id": target, "name": "HelperOrg", "members": []})
    db.db.users.insert_one({"netid": str(target), "roles": []})
    owner = {"type": "netid", "_id": "DEV_BOB"}
    identifier = db.db.urls.insert_one(
        {
            "alias": "bobs-link",
            "long_url": "https://example.com/reused",
            "deleted": False,
            "is_tracking_pixel_link": False,
            "owner": owner,
        }
    ).inserted_id
    with pytest.raises(NoSuchObjectException):
        lookup(
            app,
            db,
            "check_link_exists",
            "https://example.com/reused",
            {"type": "netid", "_id": "DEV_ALICE"},
        )
    assert lookup(app, db, "check_link_exists", "https://example.com/reused", owner) == (identifier, "bobs-link")
    db.db.urls.update_one({"_id": identifier}, {"$set": {"owner": {"type": "org", "_id": str(target)}}})
    with pytest.raises(NoSuchObjectException):
        lookup(app, db, "check_link_exists", "https://example.com/reused", {"type": "netid", "_id": str(target)})
    org_owner = {"type": "org", "_id": target}
    db.db.urls.update_one({"_id": identifier}, {"$set": {"owner": org_owner}})
    assert lookup(app, db, "check_link_exists", "https://example.com/reused", org_owner) == (identifier, "bobs-link")


@pytest.mark.parametrize("flag", ["missing", False, True, None])
@pytest.mark.parametrize("requested", [None, False, True])
def test_link_lookup_distinguishes_pixel_filter(app, db, flag, requested):
    document = {} if flag == "missing" else {"is_tracking_pixel_link": flag}
    identifier = db.db.urls.insert_one(document).inserted_id
    matches = (
        requested is None or (requested is True and flag is True) or (requested is False and flag in ("missing", False))
    )
    if matches:
        assert lookup(app, db, "get_link_info", identifier, requested)["_id"] == identifier
    else:
        with pytest.raises(NoSuchObjectException):
            lookup(app, db, "get_link_info", identifier, requested)
