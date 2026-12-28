"""Existing indexes, applied once under the startup migration lock."""

import pymongo
from pymongo.collation import Collation


def ensure_indexes(db: pymongo.database.Database) -> None:
    db.browser_sessions.create_index("expires_at", expireAfterSeconds=0)
    db.browser_sessions.create_index("netid")
    db.rate_limits.create_index("expires_at", expireAfterSeconds=0)
    db.access_tokens.create_index([("token", pymongo.TEXT)], unique=True)

    db.urls.create_index(
        [("alias", pymongo.ASCENDING)],
        partialFilterExpression={"alias": {"$exists": True}, "deleted": False},
        unique=True,
    )
    db.urls.create_index(
        [("alias", pymongo.ASCENDING)],
        name="alias_case_insensitive",
        collation=Collation("en", strength=2),
        partialFilterExpression={"alias": {"$exists": True}, "deleted": False},
    )
    db.urls.create_index([("owner._id", pymongo.ASCENDING)])
    db.urls.create_index(
        [
            ("title", pymongo.TEXT),
            ("long_url", pymongo.TEXT),
            ("owner._id", pymongo.TEXT),
            ("alias", pymongo.TEXT),
        ]
    )

    db.unsafe_links.create_index([("long_url", pymongo.TEXT)])
    db.unsafe_links.create_index([("netid", pymongo.ASCENDING)])
    db.unsafe_links.create_index([("canonical_url", pymongo.ASCENDING), ("status", pymongo.ASCENDING)])
    db.unsafe_links.create_index([("status", pymongo.ASCENDING)])

    db.visits.create_index([("link_id", pymongo.ASCENDING)])
    db.visits.create_index([("link_id", pymongo.ASCENDING), ("_id", pymongo.ASCENDING)])
    db.visits.create_index([("link_id", pymongo.ASCENDING), ("tracking_id", pymongo.ASCENDING)])
    # Daily stats and date-range exports filter one link's visits by time.
    db.visits.create_index([("link_id", pymongo.ASCENDING), ("time", pymongo.ASCENDING)])
    db.link_visitors.create_index([("link_id", pymongo.ASCENDING), ("tracking_id", pymongo.ASCENDING)], unique=True)
    db.visits.create_index([("source_ip", pymongo.ASCENDING)])
    db.visits.create_index([("mid", pymongo.ASCENDING)])
    db.visits.create_index([("uid", pymongo.ASCENDING)])
    db.visitors.create_index([("ip", pymongo.ASCENDING)], unique=True)
    db.organizations.create_index([("name", pymongo.ASCENDING)], unique=True)
    db.organizations.create_index([("domains.domain", pymongo.ASCENDING)])
    db.organizations.create_index([("members.name", pymongo.ASCENDING), ("members.netid", pymongo.ASCENDING)])
    db.organizations.create_index([("name", pymongo.TEXT), ("members.netid", pymongo.TEXT)])
    db.access_requests.create_index([("token", pymongo.ASCENDING)], unique=True)

    db.users.create_index([("netid", pymongo.ASCENDING)], unique=True)
