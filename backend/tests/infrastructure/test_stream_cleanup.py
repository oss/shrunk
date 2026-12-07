"""Streaming database results must release resources on disconnect."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId
from starlette.requests import ClientDisconnect

from shrunk.api import organizations
from shrunk.http import ClosingAsyncStreamingResponse


def test_stream_closes_generator_when_send_fails():
    closed = []

    async def body():
        try:
            yield b"first"
            yield b"second"
        finally:
            closed.append(True)

    async def send(message):
        if message["type"] == "http.response.body":
            raise OSError("client disconnected")

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    response = ClosingAsyncStreamingResponse(body())
    with pytest.raises(ClientDisconnect):
        asyncio.run(response({"type": "http", "method": "GET", "asgi": {"spec_version": "2.4"}}, receive, send))
    assert closed == [True]


def test_org_links_head_does_not_open_cursor(monkeypatch):
    monkeypatch.setattr(organizations, "get_organization", AsyncMock(return_value={"name": "org"}))
    monkeypatch.setattr(organizations, "require_org_member", AsyncMock())
    aggregate = AsyncMock()
    request = SimpleNamespace(
        method="HEAD",
        app=SimpleNamespace(state=SimpleNamespace(db=SimpleNamespace(urls=SimpleNamespace(aggregate=aggregate)))),
    )
    response = asyncio.run(organizations.get_org_links(request, str(ObjectId()), "user"))
    assert response.status_code == 200
    aggregate.assert_not_called()


def test_org_links_disconnect_closes_cursor(monkeypatch):
    monkeypatch.setattr(organizations, "get_organization", AsyncMock(return_value={"name": "org"}))
    monkeypatch.setattr(organizations, "require_org_member", AsyncMock())
    cursor = AsyncMock()
    cursor.__aenter__.return_value = cursor
    aggregate = AsyncMock(return_value=cursor)
    request = SimpleNamespace(
        method="GET",
        app=SimpleNamespace(state=SimpleNamespace(db=SimpleNamespace(urls=SimpleNamespace(aggregate=aggregate)))),
    )

    async def send(message):
        if message["type"] == "http.response.body":
            raise OSError("client disconnected")

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def check():
        response = await organizations.get_org_links(request, str(ObjectId()), "user")
        with pytest.raises(ClientDisconnect):
            await response({"type": "http", "method": "GET", "asgi": {"spec_version": "2.4"}}, receive, send)
        cursor.__aexit__.assert_awaited_once()

    asyncio.run(check())
