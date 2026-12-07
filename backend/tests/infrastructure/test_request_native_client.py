"""Access-request clients use explicit database and identity values."""

import asyncio
import pytest
from datetime import datetime, timezone
from bson import ObjectId
from pymongo import AsyncMongoClient
from shrunk.client.links_async import iter_pending_access_requests
from tests.helpers import ACCESS_REQUEST_TOKEN as TOKEN, pending_access


def test_pending_requests_require_actual_netid_ownership(app, db):
    owned, foreign, accepted, organization = [ObjectId() for _ in range(4)]
    db.db.urls.insert_many(
        [
            {
                "_id": identifier,
                "title": "Title",
                "owner": {"type": kind, "_id": owner},
                "editors": [{"type": "netid", "_id": "DEV_OWNER"}],
            }
            for identifier, kind, owner in [
                (owned, "netid", "DEV_OWNER"),
                (foreign, "netid", "OTHER"),
                (accepted, "netid", "DEV_OWNER"),
                (organization, "org", "DEV_OWNER"),
            ]
        ]
    )
    db.db.access_requests.insert_many(
        [
            {
                "link_id": identifier,
                "token": bytes([index]) * 16,
                "state": state,
                "requesting_netid": "REQUESTER",
                "created_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
            }
            for index, (identifier, state) in enumerate(
                [(owned, "pending"), (foreign, "pending"), (accepted, "accepted"), (organization, "pending")]
            )
        ]
    )

    async def query():
        async with AsyncMongoClient(**db.settings.mongo_options()) as connection:
            rows = [row async for row in iter_pending_access_requests(connection[db.db.name], "DEV_OWNER")]
            assert len(rows) == 1
            assert rows[0]["_id"] == owned
            assert rows[0]["request"]["token"] == bytes(16)
            assert rows[0]["request"]["state"] == "pending"

    asyncio.run(query())


@pytest.mark.parametrize("stage", [None, "request", "acl"])
def test_acceptance_client_rolls_back_each_write_without_http(app, db, stage):
    from pymongo.errors import OperationFailure
    from shrunk.client.links_async import resolve_access_request

    identifier = pending_access(db)
    before_request = db.db.access_requests.find_one({"token": TOKEN})
    before_link = db.db.urls.find_one({"_id": identifier})
    collection = "access_requests" if stage == "request" else "urls"
    if stage:
        validator = {"state": "pending"} if stage == "request" else {"editors": {"$size": 0}}
        db.db.command({"collMod": collection, "validator": validator})

    async def query():
        async with AsyncMongoClient(**db.settings.mongo_options()) as connection:
            native = connection[db.db.name]
            if stage:
                with pytest.raises(OperationFailure):
                    await resolve_access_request(native, TOKEN, True)
                assert await native.access_requests.find_one({"token": TOKEN}) == before_request
                assert await native.urls.find_one({"_id": identifier}) == before_link
            else:
                await resolve_access_request(native, TOKEN, True)
                row = await native.access_requests.find_one({"token": TOKEN})
                assert row["state"] == "accepted"
                assert isinstance(row["resolved_at"], datetime)
                reference = {"_id": "DEV_REQUESTER", "type": "netid"}
                assert await native.urls.find_one({"_id": identifier}) == {
                    **before_link,
                    "editors": [reference],
                    "viewers": [reference],
                }
                await resolve_access_request(native, TOKEN, True)
                await resolve_access_request(native, TOKEN, False)
                assert await native.access_requests.find_one({"token": TOKEN}) == row

    try:
        asyncio.run(query())
    finally:
        if stage:
            db.db.command({"collMod": collection, "validator": {}})


def test_acceptance_client_retains_existing_acl_identity_and_metadata(app, db):
    from shrunk.client.links_async import resolve_access_request

    identifier = pending_access(db)
    existing = {"type": "netid", "_id": "DEV_REQUESTER", "metadata": "keep"}
    db.db.urls.update_one({"_id": identifier}, {"$set": {"viewers": [existing]}})

    async def query():
        async with AsyncMongoClient(**db.settings.mongo_options()) as connection:
            native = connection[db.db.name]
            await resolve_access_request(native, TOKEN, True)
            row = await native.urls.find_one({"_id": identifier})
            assert row["viewers"] == [existing]
            assert row["editors"] == [{"_id": "DEV_REQUESTER", "type": "netid"}]

    asyncio.run(query())


@pytest.mark.parametrize("missing", ["request", "link"])
def test_acceptance_missing_record_does_not_resolve(app, db, missing):
    from shrunk.client.links_async import resolve_access_request
    from shrunk.client.exceptions import NoSuchObjectException

    identifier = pending_access(db)
    if missing == "request":
        db.db.access_requests.delete_many({})
    else:
        db.db.urls.delete_one({"_id": identifier})
    before = db.db.access_requests.find_one({"token": TOKEN})

    async def query():
        async with AsyncMongoClient(**db.settings.mongo_options()) as connection:
            native = connection[db.db.name]
            with pytest.raises(NoSuchObjectException):
                await resolve_access_request(native, TOKEN, True)
            assert await native.access_requests.find_one({"token": TOKEN}) == before

    asyncio.run(query())


def test_acceptance_client_checks_owner_and_pending_state(app, db):
    from shrunk.client.links_async import check_access_request_permission, resolve_access_request

    pending_access(db)

    async def query():
        async with AsyncMongoClient(**db.settings.mongo_options()) as connection:
            native = connection[db.db.name]
            assert await check_access_request_permission(native, TOKEN, "DEV_OWNER") is True
            assert await check_access_request_permission(native, TOKEN, "OTHER") is False
            await resolve_access_request(native, TOKEN, True)
            assert await check_access_request_permission(native, TOKEN, "DEV_OWNER") is False

    asyncio.run(query())


def test_concurrent_native_accept_and_deny_keep_acl_consistent(app, db):
    from shrunk.client.links_async import resolve_access_request

    identifier = pending_access(db)

    async def query():
        async with AsyncMongoClient(**db.settings.mongo_options()) as connection:
            native = connection[db.db.name]
            await asyncio.gather(
                resolve_access_request(native, TOKEN, True), resolve_access_request(native, TOKEN, False)
            )
            request = await native.access_requests.find_one({"token": TOKEN})
            link = await native.urls.find_one({"_id": identifier})
            assert request["state"] in ("accepted", "denied")
            expected = [{"_id": "DEV_REQUESTER", "type": "netid"}] if request["state"] == "accepted" else []
            assert link["viewers"] == expected
            assert link["editors"] == expected

    asyncio.run(query())


@pytest.mark.parametrize("orphan", [False, True])
def test_denial_client_changes_only_request_and_remains_resolved(app, db, orphan):
    from shrunk.client.links_async import resolve_access_request

    identifier = pending_access(db)
    db.db.urls.update_one(
        {"_id": identifier}, {"$set": {"viewers": [{"type": "netid", "_id": "OTHER", "metadata": "keep"}]}}
    )
    if orphan:
        db.db.urls.delete_one({"_id": identifier})
    before = db.db.urls.find_one({"_id": identifier})

    async def query():
        async with AsyncMongoClient(**db.settings.mongo_options()) as connection:
            native = connection[db.db.name]
            await resolve_access_request(native, TOKEN, False)
            row = await native.access_requests.find_one({"token": TOKEN})
            assert row["state"] == "denied"
            assert isinstance(row["resolved_at"], datetime)
            assert await native.urls.find_one({"_id": identifier}) == before
            await resolve_access_request(native, TOKEN, True)
            assert await native.access_requests.find_one({"token": TOKEN}) == row
            assert await native.urls.find_one({"_id": identifier}) == before

    asyncio.run(query())


def test_native_render_failure_cannot_resolve_or_grant_access(app, db, monkeypatch):
    from types import SimpleNamespace
    from starlette.requests import Request
    from jinja2 import TemplateNotFound
    from shrunk.api import requests as routes

    identifier = pending_access(db)
    db.db.users.insert_one({"netid": "DEV_ADMIN", "roles": [{"role": "admin"}]})
    before_request = db.db.access_requests.find_one({"token": TOKEN})
    before_link = db.db.urls.find_one({"_id": identifier})

    def unavailable_template(*_args):
        raise TemplateNotFound("access_request_resolved.html")

    monkeypatch.setattr(routes, "access_request_page", unavailable_template)

    async def query():
        async with AsyncMongoClient(**db.settings.mongo_options()) as connection:
            native = connection[db.db.name]
            application = SimpleNamespace(
                state=SimpleNamespace(db=native, settings=db.settings, logger=app.state.logger)
            )
            request = Request(
                {
                    "type": "http",
                    "method": "GET",
                    "path": "/api/core/access_request/accept",
                    "headers": [],
                    "app": application,
                    "session": {"user": {"netid": "DEV_ADMIN"}},
                    "state": {},
                }
            )
            with pytest.raises(TemplateNotFound):
                await routes.resolution_response(request, TOKEN.hex(), True, html=True)
            assert await native.access_requests.find_one({"token": TOKEN}) == before_request
            assert await native.urls.find_one({"_id": identifier}) == before_link

    asyncio.run(query())
