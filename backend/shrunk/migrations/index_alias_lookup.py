"""Index bounded alias lookups and visit clearing without changing existing aliases."""

import pymongo
from pymongo.collation import Collation

name = "index_alias_lookup"
dependencies = ["expire_legacy_access_tokens"]


def upgrade(db: pymongo.database.Database) -> None:
    db.urls.create_index(
        [("alias", pymongo.ASCENDING)],
        name="alias_case_insensitive",
        collation=Collation("en", strength=2),
        partialFilterExpression={"alias": {"$exists": True}, "deleted": False},
    )
    db.visits.create_index([("link_id", pymongo.ASCENDING), ("_id", pymongo.ASCENDING)])


def downgrade(db: pymongo.database.Database) -> None:
    db.urls.drop_index("alias_case_insensitive")
    db.visits.drop_index("link_id_1__id_1")
