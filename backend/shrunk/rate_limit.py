"""Shared fixed-window request limits; stored keys never contain IPs or credentials."""

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
from ipaddress import ip_address
from typing import Any

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError
from pymongo.asynchronous.database import AsyncDatabase


def client_ip(value: str | None) -> str:
    try:
        return str(ip_address(value or ""))
    except ValueError:
        return "unknown"


async def consume_limit(
    db: AsyncDatabase[dict[str, Any]], secret: str, kind: str, identity: str, limit: int, now: datetime
) -> int:
    """Return seconds until reset if over limit, otherwise zero."""
    epoch = int(now.timestamp())
    window = epoch // 60
    digest = hmac.new(secret.encode(), f"{kind}:{identity}".encode(), hashlib.sha256).hexdigest()
    expires = datetime.fromtimestamp((window + 1) * 60, timezone.utc)
    query = {"_id": f"{kind}:{digest}:{window}"}
    try:
        record = await db.rate_limits.find_one_and_update(
            query,
            {"$inc": {"count": 1}, "$setOnInsert": {"expires_at": expires + timedelta(minutes=1)}},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
    except DuplicateKeyError:
        record = await db.rate_limits.find_one_and_update(
            query, {"$inc": {"count": 1}}, return_document=ReturnDocument.AFTER
        )
    if record is None:
        raise PyMongoError("Rate limit counter unavailable")
    return max(1, (window + 1) * 60 - epoch) if record["count"] > limit else 0
