"""Organization search orders names with the same collation as link search and pages stably."""

import asyncio
from datetime import datetime, timezone

from pymongo import AsyncMongoClient

from shrunk.client.search_async import search_organizations


def test_mixed_case_names_paginate_without_gaps_or_repeats(db):
    names = ["banana", "Apple", "cherry", "Banana", "apple", "Cherry"]
    now = datetime.now(timezone.utc)
    db.db.organizations.insert_many(
        [{"name": name, "members": [], "deleted": False, "timeCreated": now} for name in names]
    )
    query = {"sort": {"key": "name", "order": "ascending"}, "show_all": True}

    async def page(skip):
        async with AsyncMongoClient(**db.settings.mongo_options()) as client:
            return await search_organizations(
                client[db.settings.db_name], "nobody", {**query, "pagination": {"skip": skip, "limit": 2}}
            )

    pages = [[row["name"] for row in asyncio.run(page(skip))["results"]] for skip in (0, 2, 4)]
    flat = [name for rows in pages for name in rows]
    assert sorted(flat) == sorted(names)
    assert [name.lower() for name in flat] == sorted(name.lower() for name in names)
