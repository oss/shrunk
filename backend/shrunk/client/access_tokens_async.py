"""Native async token verification; stored Argon2 hashes retain their existing format."""

from typing import Any
from shrunk.mongo_schema import MongoRef
from shrunk.client.access_token import create_token_document
from shrunk.client.exceptions import NoSuchObjectException
from bson import ObjectId
from datetime import datetime, timezone
from argon2 import PasswordHasher
from pymongo.asynchronous.database import AsyncDatabase
from starlette.concurrency import run_in_threadpool


async def verify_token(db: AsyncDatabase[dict[str, Any]], token: str) -> dict[str, Any] | None:
    try:
        lookup_key, secret = token.split(".", 1)
    except ValueError:
        return None
    document = await db.access_tokens.find_one({"lookup_key": lookup_key, "deleted": False, "disabled": {"$ne": True}})
    if document is None or not token_unexpired(document):
        return None
    try:
        await run_in_threadpool(PasswordHasher().verify, document["hashed_token"], secret)
    except Exception:
        # Retain the existing invalid-token behavior for malformed stored hashes.
        return None
    current = await db.access_tokens.find_one(
        {
            "_id": document["_id"],
            "lookup_key": lookup_key,
            "hashed_token": document["hashed_token"],
            "deleted": False,
            "disabled": {"$ne": True},
        }
    )
    return current if current is not None and token_unexpired(current) else None


def token_unexpired(document: dict[str, Any]) -> bool:
    expiry = document.get("expires_at")
    if expiry is None:
        return True
    if not isinstance(expiry, datetime):
        return False
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    return expiry > datetime.now(timezone.utc)


async def create_token(
    db: AsyncDatabase,
    owner: MongoRef,
    title: str,
    description: str,
    creator: str,
    permissions: list[str],
    lifetime_days: int = 90,
) -> str:
    token, document = await run_in_threadpool(
        create_token_document, owner, title, description, creator, permissions, PasswordHasher(), lifetime_days
    )
    await db.access_tokens.insert_one(document)
    return token


async def delete_token(db: AsyncDatabase, token_id: ObjectId, deleted_by: str) -> None:
    result = await db.access_tokens.update_one(
        {"_id": token_id, "deleted": {"$ne": True}},
        {"$set": {"deleted": True, "deleted_by": deleted_by, "deleted_time": datetime.now(timezone.utc)}},
    )
    if result.matched_count == 0 and await db.access_tokens.find_one({"_id": token_id}) is None:
        raise NoSuchObjectException
