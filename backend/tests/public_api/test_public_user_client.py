"""Public user aggregation uses the same domain pipeline without HTTP requests."""

import asyncio
from pymongo import AsyncMongoClient
from shrunk.client.users_async import get_public_users
from shrunk.client.users import user_document


def test_public_user_client_matches_existing_pipeline(app, db):
    db.db.users.insert_one(user_document("DEV_A", ["facstaff"]))
    db.db.organizations.insert_one(
        {"name": "UsersOrg", "members": [{"netid": "DEV_A", "role": "admin"}], "guests": [], "deleted": False}
    )
    db.db.urls.insert_many([{"owner": {"type": "netid", "_id": "DEV_A"}, "deleted": value} for value in (False, True)])
    operations = [{"field": "roles", "filterString": "facstaff", "specification": "contains", "type": "filter"}]

    async def query():
        async with AsyncMongoClient(**app.state.settings.mongo_options()) as connection:
            rows = await get_public_users(connection[db.db.name], operations)
            assert rows == [{"netid": "DEV_A", "roles": ["facstaff"], "linksCreated": 2, "organizations": ["UsersOrg"]}]

    asyncio.run(query())


def test_invalid_projection_is_rejected_before_aggregate(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import pytest
    from starlette.requests import Request
    from shrunk.api import public_users
    from shrunk.api_errors import ApiProblem

    aggregate = AsyncMock(side_effect=AssertionError("invalid input reached the database"))
    monkeypatch.setattr(public_users, "current_token", AsyncMock(return_value={"type": "netid", "_id": "admin"}))
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/users",
            "query_string": b"filter=invalid",
            "headers": [],
            "app": SimpleNamespace(
                state=SimpleNamespace(db=SimpleNamespace(users=SimpleNamespace(aggregate=aggregate)))
            ),
        }
    )
    with pytest.raises(ApiProblem) as error:
        asyncio.run(public_users.get_all_users(request))
    assert error.value.error_code == "INVALID_FIELD"
    aggregate.assert_not_awaited()
