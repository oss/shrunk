from shrunk.http import registered_route_paths

"""Public API creation prefixes and reuse work without framework requests."""

import asyncio
from bson import ObjectId
from pymongo import AsyncMongoClient
import pytest
from shrunk.client.links_async import create_public_link


@pytest.mark.parametrize(
    ("owner_type", "super_token", "prefix"), [("org", False, "OwnerOrg"), ("org", True, "who"), ("netid", True, "who")]
)
def test_public_link_client_prefix_and_reuse(app, db, owner_type, super_token, prefix):
    org_id = ObjectId()
    db.db.organizations.insert_one({"_id": org_id, "name": "Owner Org", "members": [], "deleted": False})
    owner = {"_id": org_id if owner_type == "org" else "DEV_OWNER", "type": owner_type}

    async def query():
        async with AsyncMongoClient(**app.state.settings.mongo_options()) as connection:
            native = connection[db.db.name]
            args = (
                native,
                "Public",
                "https://example.com",
                "PUBLIC_ALIAS",
                None,
                owner,
                "127.0.0.1",
                app.state.settings,
                app.state.logger,
            )
            identifier, alias, reused = await create_public_link(
                *args, route_paths=registered_route_paths(app), created_with_super_token=super_token
            )
            assert alias == prefix + "-public_alias"
            assert reused is False
            document = await native.urls.find_one({"_id": identifier})
            assert document["owner"] == owner
            assert document["created_using_api"] is True
            assert await create_public_link(
                *args,
                route_paths=registered_route_paths(app),
                created_with_super_token=super_token,
                check_existing=True,
            ) == (
                identifier,
                alias,
                True,
            )
            assert await native.urls.count_documents({}) == 1

    asyncio.run(query())


def test_public_pixel_client_metadata(app, db):
    org_id = ObjectId()
    db.db.organizations.insert_one({"_id": org_id, "name": "Owner Org", "members": [], "deleted": False})

    async def query():
        async with AsyncMongoClient(**app.state.settings.mongo_options()) as connection:
            native = connection[db.db.name]
            identifier, alias, reused = await create_public_link(
                native,
                "Pixel",
                "http://example.com",
                None,
                None,
                {"_id": org_id, "type": "org"},
                "127.0.0.1",
                app.state.settings,
                app.state.logger,
                route_paths=registered_route_paths(app),
                created_with_super_token=False,
                is_tracking_pixel=True,
                extension=".gif",
            )
            assert alias.startswith("OwnerOrg-")
            assert alias.endswith(".gif")
            assert reused is False
            document = await native.urls.find_one({"_id": identifier})
            assert document["is_tracking_pixel_link"] is True
            assert document["is_trackingpixel_legacy_endpoint"] is False
            assert document["created_using_api"] is True

    asyncio.run(query())


def test_public_accessible_client_uses_identity_and_org_acl(app, db):
    from datetime import datetime
    from shrunk.client.links_async import iter_public_user_links, public_user_links_query

    org_id = ObjectId()
    db.db.organizations.insert_one(
        {"_id": org_id, "name": "Owner", "members": [{"netid": "DEV_USER", "role": "member"}], "deleted": False}
    )
    identifiers = []
    for i, changes in enumerate(
        [
            {"owner": {"type": "netid", "_id": "DEV_USER"}},
            {"viewers": [{"_id": org_id, "type": "org"}]},
            {"deleted": True},
        ]
    ):
        identifiers.append(
            db.db.urls.insert_one(
                {
                    "owner": {"_id": "DEV_OTHER", "type": "netid"},
                    "title": "Title",
                    "long_url": "https://example.com",
                    "timeCreated": datetime(2026, 1, 1),
                    "alias": str(i),
                    "deleted": False,
                    "is_tracking_pixel_link": False,
                    **changes,
                }
            ).inserted_id
        )

    async def query():
        async with AsyncMongoClient(**app.state.settings.mongo_options()) as connection:
            native = connection[db.db.name]
            rows = [
                row async for row in iter_public_user_links(native, await public_user_links_query(native, "DEV_USER"))
            ]
            assert [row["_id"] for row in rows] == identifiers[:2]
            assert rows[0]["owner"] == {"type": "netid", "_id": "DEV_USER"}

    asyncio.run(query())


def test_public_patch_and_visit_clients_without_request(app, db):
    from datetime import datetime, timezone
    from shrunk.client.links_async import patch_public_link, get_visits
    from shrunk.client.exceptions import NoSuchObjectException

    identifier = db.db.urls.insert_one({"deleted": False, "is_tracking_pixel_link": False}).inserted_id
    db.db.visits.insert_many(
        [
            {"link_id": identifier, "mid": "a", "uid": "x", "source": "mail"},
            {"link_id": identifier, "mid": "b", "uid": "x", "source": "web"},
            {"link_id": ObjectId(), "mid": "a", "uid": "x"},
        ]
    )

    async def query():
        async with AsyncMongoClient(**app.state.settings.mongo_options()) as connection:
            native = connection[db.db.name]
            expiration = datetime(2027, 1, 1, tzinfo=timezone.utc)
            await patch_public_link(native, identifier, {"deleted": True, "expiration_time": expiration}, "DEV_OWNER")
            deleted = await native.urls.find_one({"_id": identifier})
            assert deleted["deleted"] is True
            assert deleted["deleted_by"] == "DEV_OWNER"
            assert deleted["expiration_time"] == expiration
            with pytest.raises(NoSuchObjectException):
                await patch_public_link(native, identifier, {"deleted": True, "expiration_time": None}, "OTHER")
            assert await native.urls.find_one({"_id": identifier}) == deleted
            await patch_public_link(native, identifier, {"deleted": False, "expiration_time": None}, "DEV_OWNER")
            restored = await native.urls.find_one({"_id": identifier})
            assert restored == {
                "_id": identifier,
                "deleted": False,
                "is_tracking_pixel_link": False,
                "expiration_time": None,
                "deleted_by": None,
                "deleted_time": None,
            }
            assert len(await get_visits(native, identifier)) == 2
            assert len(await get_visits(native, identifier, mid=["a"], uid="x")) == 1
            assert await get_visits(native, identifier, uid=[]) == []
            assert len(await get_visits(native, identifier, source="web")) == 1

    asyncio.run(query())
