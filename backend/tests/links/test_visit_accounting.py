"""Atomic counters, visitor identities and events under real replica-set contention."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from bson import ObjectId
from pymongo import AsyncMongoClient
from pymongo.errors import OperationFailure
import pytest

from shrunk.client.links_async import record_visit, clear_visits


@pytest.fixture
def link(db, monkeypatch):
    identifier = ObjectId()
    db.db.urls.insert_one(
        {
            "_id": identifier,
            "alias": "atomic-visits",
            "deleted": False,
            "long_url": "https://example.com",
            "visits": 0,
            "unique_visits": 0,
        }
    )
    return identifier


def event(link_id, tracking_id):
    return {
        "link_id": link_id,
        "alias": "atomic-visits",
        "tracking_id": tracking_id,
        "time": datetime.now(timezone.utc),
        "source_ip": "127.0.0.1",
    }


def visits(db, link_id, tracking_ids):
    async def run():
        async with AsyncMongoClient(**db.settings.mongo_options()) as client:
            semaphore = asyncio.Semaphore(32)

            async def write(tracking_id):
                async with semaphore:
                    await record_visit(client[db.settings.db_name], event(link_id, tracking_id))

            await asyncio.gather(*(write(value) for value in tracking_ids))

    asyncio.run(run())


def clear(db, link_id):
    async def run():
        async with AsyncMongoClient(**db.settings.mongo_options()) as client:
            await clear_visits(client[db.settings.db_name], link_id)

    asyncio.run(run())


@pytest.mark.parametrize("visitor_count", [1, 5])
def test_concurrent_first_visits_count_each_identity_once(db, link, visitor_count):
    visits(db, link, [f"visitor-{i % visitor_count}" for i in range(200)])
    row = db.db.urls.find_one({"_id": link})
    assert row["visits"] == db.db.visits.count_documents({"link_id": link}) == 200
    assert row["unique_visits"] == visitor_count


@pytest.mark.parametrize("failure", ["counter", "event"])
def test_visit_write_failures_rollback_all_accounting(db, link, failure):
    collection = {"counter": "urls", "event": "visits"}[failure]
    validator = {"unique_visits": 0} if failure == "counter" else {"tracking_id": {"$ne": "blocked"}}
    db.db.command("collMod", collection, validator=validator)
    try:
        with pytest.raises(OperationFailure):
            visits(db, link, ["blocked"])
        row = db.db.urls.find_one({"_id": link})
        assert row["visits"] == row["unique_visits"] == 0
        assert db.db.link_visitors.count_documents({"link_id": link}) == 0
        assert db.db.visits.count_documents({"link_id": link}) == 0
    finally:
        db.db.command("collMod", collection, validator={})


@pytest.mark.parametrize("tracking_id", [None, "existing-cookie"])
def test_legacy_events_and_clearing_do_not_double_count(db, link, tracking_id):
    db.db.visits.insert_one(event(link, tracking_id))
    db.db.urls.update_one({"_id": link}, {"$set": {"visits": 1, "unique_visits": 1}})
    visits(db, link, [tracking_id])
    assert db.db.urls.find_one({"_id": link})["unique_visits"] == 1
    db.db.link_visitors.insert_one({"link_id": link, "tracking_id": tracking_id})
    clear(db, link)
    assert db.db.link_visitors.count_documents({"link_id": link}) == 0
    assert db.db.visits.count_documents({"link_id": link}) == 0
    visits(db, link, [tracking_id])
    row = db.db.urls.find_one({"_id": link})
    assert row["visits"] == row["unique_visits"] == 1


def test_clearing_and_visiting_concurrently_keep_counts_consistent(db, link):
    visits(db, link, ["cookie"] * 10)
    with ThreadPoolExecutor(max_workers=2) as pool:
        writes = pool.submit(visits, db, link, ["cookie"] * 32)
        cleared = pool.submit(clear, db, link)
        writes.result()
        cleared.result()
    row = db.db.urls.find_one({"_id": link})
    count = db.db.visits.count_documents({"link_id": link})
    assert row["visits"] == count
    assert row["unique_visits"] == int(count > 0)


def test_first_visit_after_flask_clear_ignores_stale_visitor(db, link):
    db.db.link_visitors.insert_one({"link_id": link, "tracking_id": "cookie"})
    visits(db, link, ["cookie", "cookie"])
    row = db.db.urls.find_one({"_id": link})
    assert (row["visits"], row["unique_visits"]) == (2, 1)


def test_clear_uses_bounded_transactions_and_preserves_other_links(db, link, monkeypatch):
    from pymongo.asynchronous.collection import AsyncCollection
    from shrunk.client import links_async

    monkeypatch.setattr(links_async, "CLEAR_VISITS_BATCH_SIZE", 3)
    db.db.visits.insert_many([event(link, f"cookie-{i % 2}") for i in range(11)])
    db.db.urls.update_one({"_id": link}, {"$set": {"visits": 11, "unique_visits": 2}})
    other = ObjectId()
    db.db.visits.insert_one(event(other, "cookie"))
    original = AsyncCollection.delete_many
    sizes = []

    async def bounded(collection, query, *args, **kwargs):
        if collection.name == "visits":
            size = await collection.count_documents(query, session=kwargs.get("session"))
            assert size <= 3, "unbounded visit deletion inside one transaction"
            sizes.append(size)
        return await original(collection, query, *args, **kwargs)

    monkeypatch.setattr(AsyncCollection, "delete_many", bounded)
    clear(db, link)
    assert sizes == [3, 3, 3, 2]
    assert db.db.visits.count_documents({"link_id": other}) == 1
    assert db.db.visits.count_documents({"link_id": link}) == 0
    row = db.db.urls.find_one({"_id": link})
    assert (row["visits"], row["unique_visits"]) == (0, 0)
