"""A failed visit write must not block the redirect, and must not leave partial counters."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pymongo.errors
import pytest
from bson import ObjectId
from starlette.requests import Request

from shrunk.api import redirects
from tests.helpers import wait_for_visit_count


def test_record_failure_is_swallowed(monkeypatch):
    async def fail(*_args):
        raise pymongo.errors.AutoReconnect("down")

    monkeypatch.setattr(redirects, "record_visit", fail)

    async def no_location(*_args):
        return "", ""

    monkeypatch.setattr(redirects, "location_codes", no_location)
    request = SimpleNamespace(client=None, headers={}, app=SimpleNamespace(state=SimpleNamespace(db=None)))
    link = {"_id": ObjectId(), "alias": "a"}
    asyncio.run(redirects.record_link_visit(request, link, "tracking"))


def test_geoip_failure_does_not_block_the_redirect(monkeypatch):
    recorded = []

    async def broken(*_args):
        raise FileNotFoundError("GeoLite2-City.mmdb")

    async def record(_db, visit):
        recorded.append(visit)

    monkeypatch.setattr(redirects, "location_codes", broken)
    monkeypatch.setattr(redirects, "record_visit", record)
    request = SimpleNamespace(client=None, headers={}, app=SimpleNamespace(state=SimpleNamespace(db=None)))
    asyncio.run(redirects.record_link_visit(request, {"_id": ObjectId(), "alias": "a"}, "tracking"))
    assert (recorded[0]["state_code"], recorded[0]["country_code"]) == (None, None)


@pytest.mark.parametrize(
    ("pixel", "range_header", "status"),
    [(False, None, 302), (True, None, 200), (True, "bytes=1000-", 416)],
    ids=["redirect", "pixel", "pixel-range-error"],
)
def test_response_finishes_before_slow_visit_write(monkeypatch, pixel, range_header, status):
    async def exercise():
        started, release, sent = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def slow(*args):
            started.set()
            await release.wait()

        link = {
            "_id": ObjectId(),
            "alias": "pixel.gif" if pixel else "link",
            "long_url": "https://example.com",
            "is_tracking_pixel_link": pixel,
        }
        monkeypatch.setattr(redirects, "get_link_info_by_alias", AsyncMock(return_value=link))
        monkeypatch.setattr(redirects, "tracking_id_for", AsyncMock(return_value="cookie"))
        monkeypatch.setattr(redirects, "record_link_visit", slow)
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/core/t/pixel.gif" if pixel else "/link",
            "query_string": b"",
            "headers": [(b"host", b"localhost")] + ([(b"range", range_header.encode())] if range_header else []),
            "scheme": "http",
            "server": ("localhost", 80),
            "app": SimpleNamespace(
                state=SimpleNamespace(db=None, settings=SimpleNamespace(session_cookie_secure=False))
            ),
        }

        async def send(message):
            if message["type"] == "http.response.start":
                assert message["status"] == status
            if message["type"] == "http.response.body" and not message.get("more_body"):
                sent.set()

        async def request():
            response = await (
                redirects.serve_tracking_pixel(Request(scope), "pixel.gif")
                if pixel
                else redirects.serve_shortened_links(Request(scope), "link")
            )
            await response(scope, AsyncMock(), send)

        task = asyncio.create_task(request())
        try:
            await asyncio.wait_for(started.wait(), 2)
            assert sent.is_set(), "visit write started before response body was sent"
        finally:
            release.set()
            await task

    asyncio.run(exercise())


@pytest.mark.parametrize("observed", [0, 2])
def test_background_wait_rejects_missing_or_extra_visits(monkeypatch, observed):
    clock = iter([0, 11])
    monkeypatch.setattr("time.monotonic", lambda: next(clock))
    db = SimpleNamespace(visits=SimpleNamespace(count_documents=lambda query: observed))
    with pytest.raises(AssertionError, match="expected 1 persisted visits"):
        wait_for_visit_count(db, ObjectId(), 1)


def test_background_wait_accepts_synchronous_and_delayed_persistence(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda duration: None)
    for values in ([1], [0, 0, 1]):
        counts = iter(values)
        db = SimpleNamespace(visits=SimpleNamespace(count_documents=lambda query: next(counts)))
        wait_for_visit_count(db, ObjectId(), 1)
