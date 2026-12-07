"""Creating a link must never request an attacker-controlled destination."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
import requests
from bson import ObjectId
from shrunk.client import links_async


def test_creation_does_not_fetch_destination(monkeypatch):
    head = Mock(side_effect=AssertionError("destination was fetched"))
    monkeypatch.setattr(requests, "head", head)
    monkeypatch.setattr(links_async, "long_url_is_blocked", AsyncMock(return_value=False))
    monkeypatch.setattr(links_async, "assert_valid_acl_entry", AsyncMock())
    monkeypatch.setattr(links_async, "_api_link_prefix", AsyncMock(return_value=None))
    monkeypatch.setattr(links_async, "_validate_link_acl", AsyncMock())
    monkeypatch.setattr(links_async, "_resolve_link_alias", AsyncMock(return_value="safe-alias"))
    db = SimpleNamespace(
        urls=SimpleNamespace(insert_one=AsyncMock(return_value=SimpleNamespace(inserted_id=ObjectId())))
    )
    asyncio.run(
        links_async.create_link(
            db,
            "test",
            "https://example.test",
            "safe-alias",
            None,
            {"type": "netid", "_id": "user"},
            "127.0.0.1",
            Mock(),
            Mock(),
            route_paths=(),
            domain="",
            editors=[],
            viewers=[],
            bypass_security_measures=True,
            is_tracking_pixel_link=False,
            extension="",
        )
    )
    head.assert_not_called()
