from datetime import datetime, timezone, timedelta
from typing import List
import uuid
import hashlib

from argon2 import PasswordHasher

from shrunk.mongo_schema import AccessTokenDocument, AccessTokenSummaryDocument, MongoRef


ACCESS_TOKEN_PERMISSIONS = [
    "read:users",
    "read:organizations",
    "create:organizations",
    "read:links",
    "create:links",
    "update:links",
    "read:tracking-pixels",
    "create:tracking-pixels",
]


def token_summary(token: AccessTokenDocument) -> AccessTokenSummaryDocument:
    return {
        "id": str(token["_id"]),
        "title": token["title"],
        "owner": str(token["owner"]["_id"]),
        "description": token["description"],
        "created_by": token["created_by"],
        "created_date": token["created_date"],
        "permissions": token["permissions"],
        "deleted": token["deleted"],
        "deleted_by": token["deleted_by"],
        "deleted_time": token["deleted_time"],
    }


def create_token_document(
    owner: MongoRef,
    title: str,
    description: str,
    creator: str,
    permissions: List[str],
    hasher: PasswordHasher,
    lifetime_days: int = 90,
) -> tuple[str, AccessTokenDocument]:
    if not 1 <= lifetime_days <= 90:
        raise ValueError("Token lifetime must be between 1 and 90 days")
    token = uuid.uuid4()
    lookup_key = hashlib.sha256(str(token).encode()).hexdigest()[:16]
    user_token = f"{lookup_key}.{token}"
    hashed_token = hasher.hash(str(token))

    created = datetime.now(timezone.utc)
    document: AccessTokenDocument = {
        "owner": owner,
        "title": title,
        "description": description,
        "hashed_token": hashed_token,
        "lookup_key": lookup_key,
        "created_by": creator,  # the creator's netid
        "created_date": created,
        "expires_at": created + timedelta(days=lifetime_days),
        "permissions": permissions,
        "deleted": False,
        "deleted_by": None,
        "deleted_time": None,
    }
    return user_token, document
