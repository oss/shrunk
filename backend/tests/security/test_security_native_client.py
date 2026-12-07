from shrunk.http import registered_route_paths

"""Review clients work with explicit dependencies and no HTTP request."""

import asyncio
from datetime import datetime
from bson import ObjectId
from pymongo import AsyncMongoClient
import pytest
from shrunk.client.security_async import reject_link, get_unsafe_link_document
from shrunk.client.exceptions import InvalidStateChange, NoSuchObjectException
from tests.helpers import pending_security_link as pending


def test_reject_client_is_conditional_and_request_independent(app, db):
    identifier = db.db.unsafe_links.insert_one({"status": "pending", "title": "Review"}).inserted_id

    async def query():
        async with AsyncMongoClient(**db.settings.mongo_options()) as connection:
            native = connection[db.db.name]
            await reject_link(native, "DEV_ADMIN", identifier)
            denied = await get_unsafe_link_document(native, identifier)
            assert denied["status"] == "denied"
            assert len(denied["security_update_history"]) == 1
            assert isinstance(denied["security_update_history"][0]["timestamp"], datetime)
            with pytest.raises(InvalidStateChange):
                await reject_link(native, "OTHER_ADMIN", identifier)
            assert await get_unsafe_link_document(native, identifier) == denied
            with pytest.raises(NoSuchObjectException):
                await reject_link(native, "DEV_ADMIN", ObjectId())
            assert await native.urls.count_documents({}) == 0

    asyncio.run(query())


@pytest.mark.parametrize("stage", [None, "insert", "metadata"])
def test_promote_client_preserves_metadata_and_rolls_back(app, db, stage):
    from pymongo.errors import OperationFailure
    from shrunk.client.security_async import promote_link

    identifier, before = pending(db)
    if stage:
        validator = {"title": {"$ne": "Review"}} if stage == "insert" else {"origin_metadata": {"$exists": False}}
        db.db.command({"collMod": "urls", "validator": validator})

    async def query():
        async with AsyncMongoClient(**db.settings.mongo_options()) as connection:
            native = connection[db.db.name]
            if stage:
                with pytest.raises(OperationFailure):
                    await promote_link(
                        native,
                        "DEV_ADMIN",
                        identifier,
                        db.settings,
                        app.state.logger,
                        route_paths=registered_route_paths(app),
                    )
                assert await native.urls.count_documents({}) == 0
                assert await get_unsafe_link_document(native, identifier) == before
            else:
                created = await promote_link(
                    native,
                    "DEV_ADMIN",
                    identifier,
                    db.settings,
                    app.state.logger,
                    route_paths=registered_route_paths(app),
                )
                row = await native.urls.find_one({"_id": created})
                assert row is not None
                assert created != identifier
                for field in before.keys() - {"_id", "status", "netid_of_last_modifier", "security_update_history"}:
                    assert row[field] == before[field]
                assert not ({"status", "netid_of_last_modifier", "security_update_history"} & row.keys())
                with pytest.raises(InvalidStateChange):
                    await promote_link(
                        native,
                        "OTHER_ADMIN",
                        identifier,
                        db.settings,
                        app.state.logger,
                        route_paths=registered_route_paths(app),
                    )
                assert await native.urls.count_documents({}) == 1

    try:
        asyncio.run(query())
    finally:
        if stage:
            db.db.command({"collMod": "urls", "validator": {}})


def test_promote_client_concurrent_approvals_create_one_link(app, db):
    from shrunk.client.security_async import promote_link

    identifier, _before = pending(db)

    async def query():
        async with AsyncMongoClient(**db.settings.mongo_options()) as connection:
            native = connection[db.db.name]
            results = await asyncio.gather(
                promote_link(
                    native,
                    "DEV_ADMIN",
                    identifier,
                    db.settings,
                    app.state.logger,
                    route_paths=registered_route_paths(app),
                ),
                promote_link(
                    native,
                    "OTHER_ADMIN",
                    identifier,
                    db.settings,
                    app.state.logger,
                    route_paths=registered_route_paths(app),
                ),
                return_exceptions=True,
            )
            assert sum(isinstance(result, ObjectId) for result in results) == 1
            assert sum(isinstance(result, InvalidStateChange) for result in results) == 1
            assert await native.urls.count_documents({}) == 1
            assert len((await get_unsafe_link_document(native, identifier))["security_update_history"]) == 1

    asyncio.run(query())
