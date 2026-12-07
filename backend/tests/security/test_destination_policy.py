"""Destination validation is consistent and does not resolve or fetch hosts."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from shrunk.client.links_async import long_url_is_blocked
from shrunk.util.string import valid_destination


@pytest.mark.parametrize(
    ("url", "valid"),
    [
        ("https://example.com/path?q=one#section", True),
        ("HTTP://sub.example.com:8080/", True),
        ("https://bücher.example/", True),
        ("https://8.8.8.8/", True),
        ("https://[2606:4700:4700::1111]/", True),
        ("ftp://example.com/", False),
        ("javascript:alert(1)", False),
        ("http://localhost/", False),
        ("http://a.localhost/", False),
        ("http://router.local/", False),
        ("http://127.0.0.1/", False),
        ("http://192.168.1.1/", False),
        ("http://169.254.169.254/", False),
        ("http://[::1]/", False),
        ("http://[::ffff:127.0.0.1]/", False),
        ("http://224.0.0.1/", False),
        ("http://2130706433/", False),
        ("http://0x7f000001/", False),
        ("http://0x7f.0.0.0x1/", False),
        ("http://127.1/", False),
        ("https://user:pass@example.com/", False),
        ("https://example.com:99999/", False),
        ("https://example.com\\@localhost/", False),
        ("https://example.com/\n", False),
        ("https://example.com/" + "a" * 8193, False),
    ],
)
def test_destination_contract(url, valid):
    assert valid_destination(url) is valid


def test_invalid_destination_is_rejected_before_database_lookup():
    lookup = AsyncMock()
    db = SimpleNamespace(phishTank=SimpleNamespace(find_one=lookup))
    assert asyncio.run(long_url_is_blocked(db, "http://127.0.0.1/"))
    lookup.assert_not_awaited()
