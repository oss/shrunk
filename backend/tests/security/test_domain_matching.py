"""Blocklist matching uses normalized host boundaries."""

import pytest
from shrunk.util.string import domain_matches, get_domain


@pytest.mark.parametrize(
    ("host", "blocked", "expected"),
    [
        ("https://Sub.Example.COM.:443/path", "example.com", True),
        ("https://notexample.com", "example.com", False),
        ("https://example.com.evil.test", "example.com", False),
        ("https://bücher.example/", "xn--bcher-kva.example", True),
        ("https://[2001:DB8::1]:443/", "2001:db8::1", True),
        ("https://[2001:db8::2]/", "2001:db8::1", False),
    ],
)
def test_host_boundaries(host, blocked, expected):
    assert domain_matches(host, blocked) is expected


def test_malformed_host_is_not_normalized():
    assert get_domain("https://example.com:bad") == ""


def test_large_blocklist_checks_all_batches_and_legacy_hosts(db):
    from shrunk.client.links_async import long_url_is_blocked
    from tests.helpers import run_database_operation

    db.db.grants.insert_many({"role": "blocked_url", "entity": f"unrelated-{i}.example"} for i in range(250))
    db.db.grants.insert_one({"role": "blocked_url", "entity": "HTTPS://ExAmPlE.CoM.:443/path"})
    assert run_database_operation(db, long_url_is_blocked, "https://sub.example.com/path") is True
    assert run_database_operation(db, long_url_is_blocked, "https://notexample.com/path") is False


def test_blocklist_database_failure_does_not_allow_destination():
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock
    from pymongo.errors import ExecutionTimeout
    from shrunk.client.links_async import long_url_is_blocked

    cursor = MagicMock()
    cursor.batch_size.return_value = cursor
    cursor.max_time_ms.return_value = cursor
    cursor.__aenter__ = AsyncMock(side_effect=ExecutionTimeout("query timed out"))
    cursor.__aexit__ = AsyncMock()
    db = SimpleNamespace(
        phishTank=SimpleNamespace(find_one=AsyncMock(return_value=None)), grants=SimpleNamespace(find=lambda *_: cursor)
    )
    with pytest.raises(ExecutionTimeout):
        asyncio.run(long_url_is_blocked(db, "https://example.com"))


@pytest.mark.parametrize("blocked", [False, True])
def test_blocklist_batch_does_not_update_a_changed_destination(db, blocked):
    from shrunk.api.roles import update_matching_links
    from shrunk.api_errors import ApiProblem
    from tests.helpers import run_database_operation

    identifier = db.db.urls.insert_one({"long_url": "https://example.com/old", "deleted": blocked}).inserted_id

    def changed_during_check(_url):
        db.db.urls.update_one({"_id": identifier}, {"$set": {"long_url": "https://other.example/new"}})
        return True

    with pytest.raises(ApiProblem) as error:
        run_database_operation(
            db,
            update_matching_links,
            {"deleted": blocked},
            changed_during_check,
            {"$set": {"deleted": not blocked}},
        )
    assert error.value.status_code == 409
    row = db.db.urls.find_one({"_id": identifier})
    assert row["long_url"] == "https://other.example/new"
    assert row["deleted"] is blocked


@pytest.mark.parametrize("blocked", [False, True])
def test_blocklist_conflict_is_reported_and_retry_succeeds(client, db, monkeypatch, blocked):
    import base64
    from types import SimpleNamespace
    from pymongo.asynchronous.collection import AsyncCollection

    assert client.post("/api/core/devlogins/admin").status_code == 200
    db.db.urls.insert_one({"long_url": "https://example.com/a", "deleted": blocked, "deleted_by": "!BLOCKED"})
    if blocked:
        db.db.grants.insert_one({"role": "blocked_url", "entity": "example.com"})
    original = AsyncCollection.update_many

    async def conflict(collection, *args, **kwargs):
        if collection.name == "urls":
            return SimpleNamespace(matched_count=0)
        return await original(collection, *args, **kwargs)

    entity = "example.com" if blocked else "https://example.com"
    path = "/api/core/role/blocked_url/entity/" + base64.b32encode(entity.encode()).decode()
    method = "DELETE" if blocked else "PUT"
    kwargs = {} if blocked else {"json": {}}
    monkeypatch.setattr(AsyncCollection, "update_many", conflict)
    response = client.request(method, path, **kwargs)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "BLOCKLIST_UPDATE_CONFLICT"
    assert db.db.grants.count_documents({"role": "blocked_url", "entity": "example.com"}) == 1
    monkeypatch.setattr(AsyncCollection, "update_many", original)
    assert client.request(method, path, **kwargs).status_code == 204
    assert db.db.urls.find_one()["deleted"] is not blocked
