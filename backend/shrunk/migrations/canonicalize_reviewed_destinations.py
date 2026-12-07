"""Backfill the conservative matching key on existing security reviews."""

import pymongo
from shrunk.util.string import canonical_destination

name = "canonicalize_reviewed_destinations"
dependencies: list[str] = []


def upgrade(db: pymongo.database.Database) -> None:
    for row in db.unsafe_links.find({"canonical_url": {"$exists": False}}, {"long_url": 1}):
        if isinstance(row.get("long_url"), str):
            db.unsafe_links.update_one(
                {"_id": row["_id"], "canonical_url": {"$exists": False}},
                {"$set": {"canonical_url": canonical_destination(row["long_url"])}},
            )


def downgrade(db: pymongo.database.Database) -> None:
    db.unsafe_links.update_many({}, {"$unset": {"canonical_url": ""}})
