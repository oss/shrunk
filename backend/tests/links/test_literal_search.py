"""User search input is a literal, not a MongoDB regular expression."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from shrunk.client.links_async import alias_is_duplicate
from shrunk.client.search import _text_search_stages


@pytest.mark.parametrize("value", ["a.*", "[", "x+y", r"a\\b"])
def test_search_and_alias_escape_regex_metacharacters(value):
    import re

    escaped = re.escape(value)
    for key, field in (("title", "title"), ("alias", "alias"), ("url", "long_url")):
        assert _text_search_stages({key: value})[0]["$match"]["$and"][0][field]["$regex"] == escaped
    collection = SimpleNamespace(find_one=AsyncMock(return_value=None))
    assert asyncio.run(alias_is_duplicate(SimpleNamespace(urls=collection), value, False)) is False
    query = collection.find_one.call_args.args[0]
    assert query["alias"] == value
    assert collection.find_one.call_args.kwargs["collation"].document == {"locale": "en", "strength": 2}
    assert collection.find_one.call_args.kwargs["max_time_ms"] == 1000
