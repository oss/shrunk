"""Public membership selection stays independent of HTTP request objects."""

import asyncio
from bson import ObjectId
from pymongo import AsyncMongoClient
from shrunk.client.orgs_async import get_user_organizations


def test_user_organizations_scope_and_role(app, db):
    identifiers = [ObjectId() for _ in range(5)]
    db.db.organizations.insert_many(
        [
            {"_id": identifier, "name": name, "deleted": deleted, "members": [{"netid": netid, "role": role}]}
            for identifier, (name, deleted, netid, role) in zip(
                identifiers,
                [
                    ("First", False, "DEV_USER", "admin"),
                    ("Second", False, "DEV_USER", "guest"),
                    ("Deleted", True, "DEV_USER", "member"),
                    ("who-hidden", False, "DEV_USER", "member"),
                    ("Other", False, "DEV_OTHER", "member"),
                ],
            )
        ]
    )

    async def query():
        async with AsyncMongoClient(**app.state.settings.mongo_options()) as connection:
            native = connection[db.db.name]
            rows = await get_user_organizations(native, "DEV_USER")
            assert [(row["id"], row["role"]) for row in rows] == [(identifiers[0], "admin"), (identifiers[1], "guest")]
            assert await get_user_organizations(native, "DEV_EMPTY") == []
            assert await native.organizations.count_documents({}) == 5

    asyncio.run(query())


def test_public_org_links_scope_enrichment_and_missing_owner(app, db):
    from datetime import datetime
    import pytest
    from shrunk.client.exceptions import NoSuchObjectException
    from shrunk.client.links_async import get_public_org_links

    org_id = ObjectId()
    db.db.organizations.insert_one({"_id": org_id, "name": "Owner", "deleted": False, "members": []})
    for i, changes in enumerate(
        [
            {},
            {"is_tracking_pixel_link": True},
            {"is_tracking_pixel_link": None},
            {"deleted": True},
            {"alias": "who-hidden"},
            {"owner": {"type": "org", "_id": ObjectId()}},
        ]
    ):
        db.db.urls.insert_one(
            {
                "alias": str(i),
                "owner": {"type": "org", "_id": org_id},
                "title": "Title",
                "long_url": "https://example.com",
                "timeCreated": datetime(2026, 1, 1),
                "deleted": False,
                "is_tracking_pixel_link": False,
                **changes,
            }
        )

    async def query():
        async with AsyncMongoClient(**app.state.settings.mongo_options()) as connection:
            native = connection[db.db.name]
            rows = await get_public_org_links(native, org_id)
            assert len(rows) == 1
            assert rows[0]["owner"] == {"_id": org_id, "type": "org", "org_name": "Owner"}
            assert rows[0]["deletion_info"] == {"deleted_by": None, "delete_time": None}
            assert rows[0]["editors"] == rows[0]["viewers"] == []
            pixels = await get_public_org_links(native, org_id, True)
            assert len(pixels) == 1
            assert pixels[0]["is_tracking_pixel_link"] is True
            assert pixels[0]["alias"] == "1"
            assert await get_public_org_links(native, ObjectId()) == []
            await native.organizations.delete_one({"_id": org_id})
            with pytest.raises(NoSuchObjectException):
                await get_public_org_links(native, org_id)
            assert await native.urls.count_documents({}) == 6

    asyncio.run(query())


def test_public_org_link_cursor_closes_when_consumer_stops(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from shrunk.client import links_async

    class Cursor:
        close = AsyncMock()

        def batch_size(self, _size):
            return self

        def __aiter__(self):
            return self

        async def __anext__(self):
            return {"_id": ObjectId()}

    cursor = Cursor()
    db = SimpleNamespace(urls=SimpleNamespace(find=lambda _query: cursor))
    monkeypatch.setattr(links_async, "public_link_document", AsyncMock(return_value={"ok": True}))

    async def query():
        rows = links_async.iter_public_org_links(db, ObjectId())
        assert await anext(rows) == {"ok": True}
        await rows.aclose()

    asyncio.run(query())
    cursor.close.assert_awaited_once()


def test_public_org_creation_client_role_and_failures(app, db):
    import pytest
    from shrunk.client import orgs_async
    from shrunk.client.exceptions import OrganizationCreationFailed

    async def query():
        async with AsyncMongoClient(**app.state.settings.mongo_options()) as connection:
            native = connection[db.db.name]
            identifier = await orgs_async.create_organization(native, "Native", "DEV_OWNER")
            document = await native.organizations.find_one({"_id": identifier})
            assert document["members"][0]["role"] == "admin"
            assert document["members"][0]["netid"] == "DEV_OWNER"
            with pytest.raises(OrganizationCreationFailed):
                await orgs_async.create_organization(native, "Native", "DEV_OWNER")

    asyncio.run(query())


def test_guest_membership_transactions(app, db):
    import pytest
    from shrunk.client.exceptions import GuestMembershipConflict
    from shrunk.client.orgs_async import add_guest as add_native_guest

    other_org = ObjectId()
    native_org = ObjectId()
    existing_org = ObjectId()
    db.db.organizations.insert_many(
        [
            {"_id": other_org, "name": "Other", "deleted": False, "members": []},
            {"_id": native_org, "name": "Native", "deleted": False, "members": []},
            {
                "_id": existing_org,
                "name": "Existing",
                "deleted": False,
                "members": [{"netid": "DEV_EXISTING", "role": "member"}],
            },
        ]
    )

    async def query():
        async with AsyncMongoClient(**app.state.settings.mongo_options()) as connection:
            native = connection[db.db.name]
            assert await add_native_guest(native, native_org, "DEV_NATIVE_GUEST", "manager")
            row = await native.organizations.find_one({"_id": native_org})
            assert row["members"][0]["role"] == "guest"
            assert not await add_native_guest(native, ObjectId(), "DEV_MISSING_ORG", "manager")
            with pytest.raises(GuestMembershipConflict):
                await add_native_guest(native, other_org, "DEV_NATIVE_GUEST", "manager")
            assert await add_native_guest(native, existing_org, "DEV_EXISTING", "manager", change_existing=True)
            row = await native.organizations.find_one({"_id": existing_org})
            assert row["members"][0]["role"] == "guest"

    asyncio.run(query())
