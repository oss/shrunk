"""Newly registered routes immediately participate in alias validation."""

import asyncio
import json
from unittest.mock import AsyncMock
from types import SimpleNamespace

from fastapi import APIRouter, FastAPI, Request
import pytest

from shrunk.api.links import validate_reserved_alias
from shrunk.client.exceptions import BadAliasException
from shrunk.client.links_async import _resolve_link_alias, alias_is_reserved
from shrunk.http import registered_route_paths


def test_new_route_is_reserved_by_validation_and_creation():
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    request = Request({"type": "http", "app": app, "method": "GET", "path": "/", "headers": []})
    assert not alias_is_reserved("futurehealth", registered_route_paths(app))

    @app.get("/futurehealth")
    async def future_health():
        return {}

    response = asyncio.run(validate_reserved_alias(request, "futurehealth", "DEV_USER"))
    assert json.loads(response.body) == {"valid": False, "reason": "That alias cannot be used."}
    database = SimpleNamespace(urls=SimpleNamespace(find_one=AsyncMock(return_value=None)))
    with pytest.raises(BadAliasException):
        asyncio.run(
            _resolve_link_alias(
                database,
                "futurehealth",
                "",
                None,
                registered_route_paths(app),
                final_alias=False,
            )
        )
    database.urls.find_one.assert_not_awaited()
    assert not alias_is_reserved(
        "futurehealth",
        registered_route_paths(FastAPI()),
    )


def test_included_router_prefix_and_later_routes_are_reserved():
    app = FastAPI()
    router = APIRouter()
    app.include_router(router, prefix="/future")
    assert not alias_is_reserved("nestedhealth", registered_route_paths(app))
    router.add_api_route("/nestedhealth", lambda: {})
    assert "/future/nestedhealth" in registered_route_paths(app)
    assert alias_is_reserved("nestedhealth", registered_route_paths(app))
