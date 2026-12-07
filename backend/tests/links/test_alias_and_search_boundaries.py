"""Alias and search inputs are bounded, literal and deadline-limited before they reach MongoDB."""

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from pymongo.errors import ExecutionTimeout
from werkzeug.exceptions import BadRequest, ServiceUnavailable

from shrunk.client.link_policy import URL_MAX, URL_MIN, generate_unique_key
from shrunk.client.links_async import _resolve_link_alias, alias_is_duplicate
from shrunk.client.search import url_search_pipeline, validate_search_fields
from shrunk.client.search_async import search_links, search_organizations

QUERY: dict[str, Any] = {
    "set": [{"set": "user"}],
    "sort": {"key": "created_time", "order": "ascending"},
    "show_type": "links",
}


def run(coro: Any) -> Any:
    return asyncio.run(coro)


@pytest.mark.parametrize("value", ["", "a" * 257, None, {"$ne": ""}])
def test_alias_rejected_before_database(value: Any) -> None:
    urls = SimpleNamespace(find_one=AsyncMock())
    with pytest.raises(BadRequest):
        run(alias_is_duplicate(SimpleNamespace(urls=urls), value, False))
    urls.find_one.assert_not_called()


def test_alias_lookup_timeout_is_a_controlled_503() -> None:
    urls = SimpleNamespace(find_one=AsyncMock(side_effect=ExecutionTimeout("internal detail")))
    with pytest.raises(ServiceUnavailable, match="Alias validation timed out"):
        run(alias_is_duplicate(SimpleNamespace(urls=urls), "ordinary", False))


@pytest.mark.parametrize(("offset", "expected"), [(0, "1000"), (URL_MAX - URL_MIN, "zzzzzzzz")])
def test_random_key_uses_secure_source_over_the_full_range(offset: int, expected: str) -> None:
    with patch("secrets.randbelow", return_value=offset) as secure:
        assert generate_unique_key() == expected
    secure.assert_called_once_with(URL_MAX - URL_MIN + 1)


def test_random_alias_retries_reserved_and_duplicate() -> None:
    keys = iter(["1000", "1001", "1002"])
    duplicates = AsyncMock(side_effect=[True, False])
    with (
        patch("shrunk.client.links_async.generate_unique_key", side_effect=lambda: next(keys)),
        patch("shrunk.client.links_async.alias_is_reserved", side_effect=[True, False, False]),
        patch("shrunk.client.links_async.alias_is_duplicate", duplicates),
    ):
        alias = run(_resolve_link_alias(object(), None, ".gif", "team", [], final_alias=False))
    assert alias == "team-1002.gif"
    assert duplicates.await_args.args[1:] == ("team-1002.gif", True)


@pytest.mark.parametrize("field", ["title", "alias", "url", "query", "owner"])
@pytest.mark.parametrize("value", ["a" * 513, {"$regex": "x"}])
def test_search_fields_rejected_before_database(field: str, value: Any) -> None:
    db = SimpleNamespace(urls=SimpleNamespace(aggregate=AsyncMock()), organizations=SimpleNamespace(find=AsyncMock()))
    with pytest.raises(BadRequest):
        run(search_links(db, "user", {**QUERY, field: value}, False))
    db.urls.aggregate.assert_not_called()
    validate_search_fields({field: "a" * 512}, (field,))


@pytest.mark.parametrize("field", ["title", "alias", "url"])
def test_exact_match_score_treats_input_as_a_literal(field: str) -> None:
    value = "$title"
    pipeline = url_search_pipeline("user", {**QUERY, field: value}, [])
    assert "{'$literal': '$title'}" in str(pipeline)
    assert "['$title', '$title']" not in str(pipeline)


class Cursor:
    def __init__(self, fail_on_iterate: bool) -> None:
        self.fail_on_iterate = fail_on_iterate

    async def to_list(self) -> list[Any]:
        if self.fail_on_iterate:
            raise ExecutionTimeout("internal detail")
        return [{"count": [], "result": []}]


@pytest.mark.parametrize("failure", ["execute", "iterate"])
def test_search_timeouts_are_controlled_including_cursor_iteration(failure: str) -> None:
    async def aggregate(*_args: Any, **_kwargs: Any) -> Cursor:
        if failure == "execute":
            raise ExecutionTimeout("internal detail")
        return Cursor(True)

    db = SimpleNamespace(urls=SimpleNamespace(aggregate=aggregate))
    with pytest.raises(ServiceUnavailable, match="Search timed out"):
        run(search_links(db, "user", QUERY, False))


def test_search_and_shared_org_lookup_carry_a_deadline() -> None:
    seen: dict[str, Any] = {}

    async def aggregate(*_args: Any, **kwargs: Any) -> Cursor:
        seen["aggregate"] = kwargs["maxTimeMS"]
        return Cursor(False)

    class Orgs:
        def find(self, *_args: Any, **kwargs: Any) -> Any:
            seen["find"] = kwargs["max_time_ms"]
            return SimpleNamespace(to_list=AsyncMock(return_value=[]))

    db = SimpleNamespace(urls=SimpleNamespace(aggregate=aggregate), organizations=Orgs())
    run(search_links(db, "user", {**QUERY, "set": [{"set": "shared"}]}, False))
    assert seen == {"aggregate": 1000, "find": 1000}


@pytest.mark.parametrize("failure", [None, "execute", "iterate"])
def test_organization_search_deadline_and_timeout(failure: str | None) -> None:
    query = {"query": "[literal", "sort": {"key": "name", "order": "ascending"}, "pagination": {"skip": 0, "limit": 10}}
    seen: dict[str, Any] = {}

    async def aggregate(*_args: Any, **kwargs: Any) -> Cursor:
        seen.update(kwargs)
        if failure == "execute":
            raise ExecutionTimeout("internal detail")
        cursor = Cursor(failure == "iterate")
        if failure is None:
            cursor.to_list = AsyncMock(return_value=[{"count": [], "results": []}])  # type: ignore[method-assign]
        return cursor

    db = SimpleNamespace(organizations=SimpleNamespace(aggregate=aggregate))
    if failure:
        with pytest.raises(ServiceUnavailable, match="Organization search timed out"):
            run(search_organizations(db, "alice", query))
    else:
        assert run(search_organizations(db, "alice", query)) == {"count": 0, "results": []}
    assert seen["maxTimeMS"] == 1000
    with pytest.raises(BadRequest):
        run(search_organizations(db, "alice", {**query, "query": "a" * 513}))
