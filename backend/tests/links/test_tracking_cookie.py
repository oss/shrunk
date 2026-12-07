"""Visitor identifiers are bounded and cookies carry appropriate flags."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from bson import ObjectId
from starlette.requests import Request
from starlette.responses import Response
from shrunk.api.redirects import tracking_id_for, set_tracking_cookie


def request(cookie, scheme="http"):
    db = SimpleNamespace(
        tracking_ids=SimpleNamespace(
            insert_one=AsyncMock(return_value=SimpleNamespace(inserted_id=ObjectId("665200000000000000000501")))
        )
    )
    app = SimpleNamespace(state=SimpleNamespace(db=db, settings=SimpleNamespace(session_cookie_secure=False)))
    return Request(
        {
            "type": "http",
            "app": app,
            "scheme": scheme,
            "server": ("example.test", 443 if scheme == "https" else 80),
            "headers": [(b"cookie", f"shrunkid={cookie}".encode())],
            "path": "/",
            "method": "GET",
            "query_string": b"",
        }
    )


def test_invalid_identifiers_are_replaced_and_valid_ones_are_reused():
    for value in ("bad", "a" * 4096, "FFFFFFFFFFFFFFFFFFFFFFFF"):
        req = request(value)
        assert asyncio.run(tracking_id_for(req)) == "665200000000000000000501"
        req.app.state.db.tracking_ids.insert_one.assert_awaited_once()
    req = request("665200000000000000000502")
    assert asyncio.run(tracking_id_for(req)) == "665200000000000000000502"
    req.app.state.db.tracking_ids.insert_one.assert_not_awaited()


def test_secure_cross_site_cookie_and_local_http_cookie():
    for scheme in ("http", "https"):
        response = Response()
        set_tracking_cookie(request("", scheme), response, "665200000000000000000501")
        cookie = response.headers["set-cookie"].lower()
        assert "httponly" in cookie
        assert "max-age=31536000" in cookie
        assert ("secure" in cookie) == (scheme == "https")
        assert ("samesite=none" in cookie) == (scheme == "https")
