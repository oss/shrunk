"""Database-free checks for organization route edge cases."""

import asyncio
from datetime import datetime, timezone
import json

import jsonschema
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from pymongo.errors import DuplicateKeyError
from starlette.exceptions import HTTPException

from bson import ObjectId
from fastapi import FastAPI, Request

from shrunk.api.organizations import get_org_geoip_stats, put_org_name
from shrunk.api_errors import ApiProblem


def make_request(database: SimpleNamespace, roles: list[str]) -> Request:
    app = FastAPI()
    app.state.db = database
    request = Request({"type": "http", "app": app, "method": "GET", "path": "/", "headers": [], "query_string": b""})
    request.state.roles = roles
    return request


@pytest.mark.parametrize("role", ["member", "guest", "outsider", "admin"])
def test_fastapi_rename_requires_organization_manager(role: str) -> None:
    org_id = ObjectId("665200000000000000000201")
    org = {
        "_id": org_id,
        "name": "TestOrg",
        "timeCreated": datetime(2026, 1, 1, tzinfo=timezone.utc),
        "deleted": False,
        "members": [{"netid": "DEV_USER", "role": role, "timeCreated": datetime(2026, 1, 1)}],
        "domains": [],
        "access_tokens": [],
    }

    async def find_one(query: dict) -> dict | None:
        if "members" in query:
            return org if role == "admin" else None
        if query.get("_id") == org_id:
            return org
        return None

    async def update_one(_query: dict, update: dict) -> None:
        org.update(update["$set"])

    database = SimpleNamespace(
        organizations=SimpleNamespace(
            find_one=AsyncMock(side_effect=find_one), update_one=AsyncMock(side_effect=update_one)
        )
    )
    if role != "admin":
        with pytest.raises(HTTPException) as error:
            asyncio.run(put_org_name(make_request(database, ["user"]), str(org_id), "Renamed", "DEV_USER"))
        assert error.value.status_code == 403
        database.organizations.update_one.assert_not_awaited()
        assert org["name"] == "TestOrg"
        return
    response = asyncio.run(put_org_name(make_request(database, ["user"]), str(org_id), "Renamed", "DEV_USER"))

    assert response.status_code == 200
    assert b'"name":"Renamed"' in response.body
    assert org["name"] == "Renamed"


@pytest.mark.parametrize("name", ["invalid!", "NewName"])
def test_rename_validation_and_duplicate_index_race(app, name: str) -> None:
    identifier = ObjectId()
    database = SimpleNamespace(
        organizations=SimpleNamespace(
            find_one=AsyncMock(side_effect=[{"_id": identifier}, None]),
            update_one=AsyncMock(side_effect=DuplicateKeyError("duplicate")),
        )
    )
    with pytest.raises(ApiProblem) as error:
        asyncio.run(put_org_name(make_request(database, ["admin"]), str(identifier), name, "DEV_ADMIN"))
    assert error.value.status_code == (400 if name == "invalid!" else 409)
    documented = app.openapi()["paths"]["/api/core/org/{org_id}/rename/{new_org_name}"]["put"]["responses"]
    schema = documented[str(error.value.status_code)]["content"]["application/json"]["schema"]
    jsonschema.validate(error.value.to_dict(), schema)
    if name == "invalid!":
        database.organizations.update_one.assert_not_awaited()


def test_fastapi_org_geoip_returns_empty_shape_when_aggregate_has_no_rows() -> None:
    org_id = ObjectId("665200000000000000000201")
    cursor = SimpleNamespace(to_list=AsyncMock(return_value=[]))
    database = SimpleNamespace(organizations=SimpleNamespace(aggregate=AsyncMock(return_value=cursor)))

    response = asyncio.run(get_org_geoip_stats(make_request(database, ["admin"]), str(org_id), "DEV_ADMIN"))

    assert response.status_code == 200
    assert json.loads(response.body) == {"geoip": {"us": [], "world": []}}
