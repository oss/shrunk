"""Shared, database-free link permission and alias helpers."""

from collections.abc import Mapping
from datetime import datetime, timezone
import secrets
import string
from typing import Any, AbstractSet

from bson import ObjectId

ALPHABET = string.digits + string.ascii_lowercase
URL_MIN = 46656
URL_MAX = 2821109907455


def _owner_access(owner: Mapping[str, Any], netid: str, organization_ids: AbstractSet[ObjectId]) -> bool:
    return (owner["type"] == "netid" and owner["_id"] == netid) or (
        owner["type"] == "org" and owner["_id"] in organization_ids
    )


def may_bulk_edit(link: Mapping[str, Any], netid: str, member_org_ids: AbstractSet[ObjectId]) -> bool:
    owner = link["owner"]
    if _owner_access(owner, netid, member_org_ids):
        return True
    return any(
        editor["_id"] == netid or (editor["type"] == "org" and editor["_id"] in member_org_ids)
        for editor in link.get("editors", [])
    )


def may_bulk_own(link: Mapping[str, Any], netid: str, admin_org_ids: AbstractSet[ObjectId]) -> bool:
    return _owner_access(link["owner"], netid, admin_org_ids)


def may_bulk_transfer(link: Mapping[str, Any], netid: str, member_org_ids: AbstractSet[ObjectId]) -> bool:
    return _owner_access(link["owner"], netid, member_org_ids)


def generate_unique_key() -> str:
    value = URL_MIN + secrets.randbelow(URL_MAX - URL_MIN + 1)
    encoded = ""
    while value:
        value, remainder = divmod(value, len(ALPHABET))
        encoded = ALPHABET[remainder] + encoded
    return encoded


def accessible_links_query(netid: str, org_ids: list[ObjectId]) -> dict[str, Any]:
    access_clauses = [
        {"owner._id": netid, "owner.type": "netid"},
        {"viewers": {"$elemMatch": {"_id": netid, "type": "netid"}}},
        {"editors": {"$elemMatch": {"_id": netid, "type": "netid"}}},
    ]
    if org_ids:
        access_clauses.extend(
            [
                {"owner._id": {"$in": org_ids}, "owner.type": "org"},
                {"viewers": {"$elemMatch": {"_id": {"$in": org_ids}, "type": "org"}}},
                {"editors": {"$elemMatch": {"_id": {"$in": org_ids}, "type": "org"}}},
            ]
        )
    return {
        "deleted": False,
        "alias": {"$not": {"$regex": "^who-"}},
        "$and": [
            {"$or": [{"is_tracking_pixel_link": False}, {"is_tracking_pixel_link": {"$exists": False}}]},
            {"$or": access_clauses},
        ],
    }


def link_edit_access_query(link_id: ObjectId, netid: str, org_ids: list[ObjectId]) -> dict[str, Any]:
    return {
        "_id": link_id,
        "$or": [
            {"owner._id": netid},
            {"editors": {"$elemMatch": {"_id": netid}}},
            {"editors": {"$elemMatch": {"_id": {"$in": org_ids}}}},
            {"owner._id": {"$in": org_ids}},
        ],
    }


def link_view_access_query(link_id: ObjectId | dict[str, Any], netid: str, org_ids: list[ObjectId]) -> dict[str, Any]:
    """Links ``netid`` may view; ``link_id`` is one id or a filter such as ``{"$in": ids}``."""
    return {
        "_id": link_id,
        "$or": [
            {"owner._id": netid},
            {"editors": {"$elemMatch": {"_id": netid}}},
            {"viewers": {"$elemMatch": {"_id": netid}}},
            {"viewers": {"$elemMatch": {"_id": {"$in": org_ids}}}},
            {"owner._id": {"$in": org_ids}},
        ],
    }


def access_request_acl_additions(link: Mapping[str, Any], netid: str) -> dict[str, dict[str, str]]:
    reference = {"_id": netid, "type": "netid"}
    return {
        field: reference
        for field in ("viewers", "editors")
        if not any(entry.get("_id") == netid and entry.get("type") == "netid" for entry in link.get(field, []))
    }


def pending_access_requests_pipeline(netid: str) -> list[dict[str, Any]]:
    return [
        {"$match": {"owner._id": netid, "owner.type": "netid"}},
        {"$lookup": {"from": "access_requests", "localField": "_id", "foreignField": "link_id", "as": "request"}},
        {"$unwind": "$request"},
        {"$match": {"request.state": "pending"}},
    ]


def public_link_patch_fields(changes: Mapping[str, Any], deleted_by: str) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    if "deleted" in changes:
        fields.update(
            deleted=changes["deleted"],
            deleted_by=deleted_by if changes["deleted"] else None,
            deleted_time=datetime.now(timezone.utc) if changes["deleted"] else None,
        )
    if "expiration_time" in changes:
        fields["expiration_time"] = changes["expiration_time"]
    return fields
