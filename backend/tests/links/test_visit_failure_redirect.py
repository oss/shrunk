"""A failed visit write must not block the redirect, and must not leave partial counters."""

import asyncio
from types import SimpleNamespace

import pymongo.errors
from bson import ObjectId

from shrunk.api import redirects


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
