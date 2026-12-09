"""Batched visit export: visitor id allocation and batch boundaries."""

import asyncio
from datetime import datetime

from bson import ObjectId
import pytest
from pymongo import AsyncMongoClient

from shrunk.util.string import export_filename
from shrunk.client.links_async import EXPORT_BATCH_SIZE, anonymized_visit_batches, visitor_ids_for

LINK = ObjectId("665300000000000000000001")


def run(db, operation):
    async def main():
        async with AsyncMongoClient(**db.settings.mongo_options()) as connection:
            return await operation(connection[db.db.name])

    return asyncio.run(main())


def test_concurrent_exports_agree_on_new_visitor_ids(db):
    db.db.visitors.insert_one({"ip": "192.0.2.0"})
    ips = {f"192.0.2.{index}" for index in range(200)}

    async def allocate(database):
        return await asyncio.gather(*(visitor_ids_for(database, ips) for _ in range(5)))

    results = run(db, allocate)
    assert all(result == results[0] for result in results)
    assert results[0].keys() == ips
    stored = {visitor["ip"]: visitor["_id"] for visitor in db.db.visitors.find()}
    assert stored == results[0]


def test_export_spans_batches_with_stable_visitor_ids(db):
    total = EXPORT_BATCH_SIZE * 2 + 345
    db.db.visits.insert_many(
        {
            "link_id": LINK,
            "alias": "alias",
            "source_ip": f"10.0.{index % 7}.1",
            "tracking_id": "secret-tracking",
            "time": datetime(2026, 1, 2),
        }
        for index in range(total)
    )
    db.db.visits.insert_one({"link_id": ObjectId(), "alias": "other", "source_ip": "10.9.9.9", "time": datetime.now()})

    async def collect(database):
        return [batch async for batch in anonymized_visit_batches(database, {"link_id": LINK})]

    batches = run(db, collect)
    assert [len(batch) for batch in batches] == [EXPORT_BATCH_SIZE, EXPORT_BATCH_SIZE, 345]
    rows = [row for batch in batches for row in batch]
    assert len({row["visitor_id"] for row in rows}) == 7
    assert db.db.visitors.count_documents({}) == 7
    assert all("source_ip" not in row and "tracking_id" not in row for row in rows)


def test_export_tolerates_legacy_visits_without_source_ip(db):
    db.db.visits.insert_many(
        [
            {"link_id": LINK, "alias": "alias", "time": datetime(2026, 1, 2)},
            {"link_id": LINK, "alias": "alias", "time": datetime(2026, 1, 3)},
            {"link_id": LINK, "alias": "alias", "source_ip": "10.0.0.1", "time": datetime(2026, 1, 4)},
        ]
    )

    async def collect(database):
        return [row async for batch in anonymized_visit_batches(database, {"link_id": LINK}) for row in batch]

    rows = run(db, collect)
    assert len(rows) == 3
    assert rows[0]["visitor_id"] == rows[1]["visitor_id"] != rows[2]["visitor_id"]


@pytest.mark.parametrize(
    ("alias", "expected"),
    [
        ("spring-gala", "go-spring-gala-visits.csv"),
        ("Event_2026.v2", "go-Event_2026.v2-visits.csv"),
        ('legacy "quoted"/path\r\nnext', "go-legacy_quoted_path_next-visits.csv"),
        ("..", f"go-{LINK}-visits.csv"),
        ("", f"go-{LINK}-visits.csv"),
        (None, f"go-{LINK}-visits.csv"),
    ],
)
def test_export_filename_is_header_safe(alias, expected):
    assert export_filename(alias, "visits", "csv", str(LINK)) == expected
