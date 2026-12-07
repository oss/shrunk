"""Externally shared links do not trust request Host headers."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from bson import ObjectId
from starlette.requests import Request
import pytest
from shrunk.api import public_links
from shrunk.models.public_link import PublicCreateLink
from shrunk.settings import Settings


@pytest.mark.parametrize(
    "value",
    [
        "javascript:alert(1)",
        "https://user:pass@example.test",
        "https://example.test/path",
        "https://example.test/?x=1",
        "https://example.test:bad",
    ],
)
def test_origin_rejects_non_origin_values(value):
    with pytest.raises(ValueError, match="Public origin"):
        Settings.normalize_public_origin(value)


def test_public_link_uses_configured_origin_with_hostile_request(monkeypatch):
    monkeypatch.setattr(
        public_links, "schema_json", AsyncMock(return_value=PublicCreateLink(long_url="https://example.com"))
    )
    monkeypatch.setattr(public_links, "current_token", AsyncMock(return_value={"type": "netid", "_id": "admin"}))
    monkeypatch.setattr(public_links, "_public_link_owner", AsyncMock(return_value={"type": "netid", "_id": "admin"}))
    monkeypatch.setattr(
        public_links, "_create_public_link_from_request", AsyncMock(return_value=(ObjectId(), "example", False))
    )
    app = SimpleNamespace(state=SimpleNamespace(settings=SimpleNamespace(public_origin="https://go.example")))
    request = Request(
        {
            "type": "http",
            "app": app,
            "method": "POST",
            "path": "/api/v1/links",
            "headers": [(b"host", b"attacker.example")],
            "query_string": b"",
        }
    )
    response = asyncio.run(public_links.create_link(request))
    assert json.loads(response.body)["link"] == "https://go.example/example"
