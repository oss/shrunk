"""Small shared fixtures for backend regression tests."""

from datetime import datetime, timezone
import asyncio
from bson import ObjectId
from pymongo import AsyncMongoClient


def run_database_operation(db, operation, *args, **kwargs):
    async def run():
        async with AsyncMongoClient(**db.settings.mongo_options()) as connection:
            return await operation(connection[db.db.name], *args, **kwargs)

    return asyncio.run(run())


def seed_link(
    db,
    title,
    long_url,
    alias,
    expiration_time,
    owner,
    creator_ip,
    *,
    viewers=None,
    editors=None,
    is_tracking_pixel_link=False,
):
    alias = alias or str(ObjectId())
    document = {
        "title": title,
        "long_url": long_url,
        "alias": alias,
        "timeCreated": datetime.now(timezone.utc),
        "expiration_time": expiration_time,
        "owner": owner,
        "creator_ip": creator_ip,
        "deleted": False,
        "visits": 0,
        "unique_visits": 0,
        "domain": "",
        "viewers": viewers or [],
        "editors": editors or [],
        "is_tracking_pixel_link": is_tracking_pixel_link,
        "created_using_api": False,
    }
    for entry in document["viewers"] + document["editors"]:
        if entry["type"] == "org":
            entry["_id"] = ObjectId(entry["_id"])
    return db.db.urls.insert_one(document).inserted_id, alias


def seed_organization(db, name):
    return db.db.organizations.insert_one(
        {
            "name": name,
            "deleted": False,
            "members": [],
            "guests": [],
            "domains": [],
            "timeCreated": datetime.now(timezone.utc),
        }
    ).inserted_id


ACCESS_REQUEST_TOKEN = bytes.fromhex("1234567890abcdef1234567890abcdef")


class FixedClock:
    @staticmethod
    def now(tz=None):
        local = datetime(2026, 10, 13, 10)
        utc = datetime(2026, 10, 13, 14, tzinfo=timezone.utc)
        return local if tz is None else utc.astimezone(tz)

    @staticmethod
    def fromisoformat(value):
        return datetime.fromisoformat(value)


def search_query(**changes):
    return {
        "set": [{"set": "shared"}],
        "show_expired_links": False,
        "show_deleted_links": False,
        "sort": {"key": "created_time", "order": "ascending"},
        "show_type": "links",
        **changes,
    }


def search_document(alias, viewers=None, **changes):
    return {
        "alias": alias,
        "title": "Different",
        "long_url": "https://example.com",
        "timeCreated": datetime(2026, 1, 1, tzinfo=timezone.utc),
        "visits": 0,
        "owner": {"type": "netid", "_id": "DEV_BOB"},
        "deleted": False,
        "editors": [],
        "viewers": viewers or [],
        **changes,
    }


def pending_access(db):
    identifier = db.db.urls.insert_one(
        {"owner": {"type": "netid", "_id": "DEV_OWNER"}, "title": "Shared link", "editors": [], "viewers": []}
    ).inserted_id
    db.db.access_requests.insert_one(
        {
            "token": ACCESS_REQUEST_TOKEN,
            "link_id": identifier,
            "requesting_netid": "DEV_REQUESTER",
            "state": "pending",
            "created_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
            "resolved_at": None,
        }
    )
    return identifier


def pending_security_link(db, **changes):
    document = {
        "title": "Review",
        "alias": "Who-Review.png",
        "long_url": "https://example.com/review",
        "timeCreated": datetime(2026, 1, 1, tzinfo=timezone.utc),
        "visits": 0,
        "unique_visits": 0,
        "deleted": False,
        "creator_ip": "192.0.2.1",
        "expiration_time": datetime(2027, 1, 1, tzinfo=timezone.utc),
        "owner": {"type": "netid", "_id": "DEV_USER"},
        "domain": "custom.example",
        "viewers": [],
        "editors": [],
        "is_tracking_pixel_link": True,
        "created_using_api": True,
        "is_trackingpixel_legacy_endpoint": True,
        "origin_metadata": {"retain": True},
    }
    document.update(changes)
    document.update(status="pending", netid_of_last_modifier=None)
    identifier = db.db.unsafe_links.insert_one(document).inserted_id
    return identifier, db.db.unsafe_links.find_one({"_id": identifier})


def wait_for_visit_count(db, link_id, count):
    """Observe background accounting before checking its exact persisted result."""
    import time

    deadline = time.monotonic() + 10
    while db.visits.count_documents({"link_id": link_id}) != count:
        assert time.monotonic() < deadline, f"expected {count} persisted visits"
        time.sleep(0.01)
