"""Native security review operations with explicit database dependencies."""

from typing import Any
import logging
from pymongo import ReturnDocument, ReadPreference
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern
from shrunk.client.security import pending_link_metadata
from shrunk.settings import Settings
from starlette.concurrency import run_in_threadpool
from shrunk.client.security import SECURITY_TOGGLE_PIPELINE, security_state_defaults, safe_browsing_lookup
from shrunk.client.exceptions import LinkIsPendingOrRejected, SecurityServiceUnavailable
from bson import ObjectId
from shrunk.client.exceptions import NoSuchObjectException, InvalidStateChange
from shrunk.client.security import security_status_update
from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase
from shrunk.util.string import canonical_destination


async def get_number_of_pending_links(db: AsyncDatabase[dict[str, Any]]) -> int:
    return await db.unsafe_links.count_documents({"status": "pending"}, maxTimeMS=30000)


async def get_unsafe_link_document(
    db: AsyncDatabase[dict[str, Any]], link_id: ObjectId, *, session: AsyncClientSession | None = None
) -> dict[str, Any]:
    link = await db.unsafe_links.find_one({"_id": link_id}, session=session)
    if link is None:
        raise NoSuchObjectException
    return link


async def get_security_state(db: AsyncDatabase[dict[str, Any]], settings: Settings) -> dict[str, Any]:
    state = await db.security_settings.find_one_and_update(
        {"_id": "safe_browsing"},
        {"$setOnInsert": security_state_defaults(settings)},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    assert state is not None
    return state


async def toggle_security(db: AsyncDatabase[dict[str, Any]], settings: Settings) -> bool:
    await get_security_state(db, settings)
    state = await db.security_settings.find_one_and_update(
        {"_id": "safe_browsing"},
        SECURITY_TOGGLE_PIPELINE,
        return_document=ReturnDocument.AFTER,
    )
    assert state is not None
    return bool(state["enabled"])


async def security_risk_detected(
    db: AsyncDatabase[dict[str, Any]], long_url: str, settings: Settings, logger: logging.Logger
) -> bool:
    if not (await get_security_state(db, settings))["enabled"]:
        return False
    denied = await db.unsafe_links.find_one(
        {
            "$or": [{"canonical_url": canonical_destination(long_url)}, {"long_url": long_url}],
            "status": {"$in": ["pending", "denied"]},
        }
    )
    if denied:
        raise LinkIsPendingOrRejected
    stored = await db.unsafe_links.find_one({"long_url": long_url, "status": "approved"})
    status = stored["status"] if stored is not None else None
    if status == "approved":
        return False
    detected, message = await run_in_threadpool(
        safe_browsing_lookup,
        long_url,
        settings.google_safebrowse_api_key.get_secret_value(),
        logger,
    )
    await db.security_settings.update_one(
        {"_id": "safe_browsing", "enabled": True}, {"$set": {"latest_status": message}}
    )
    if message != "ON":
        raise SecurityServiceUnavailable
    return detected


async def review_link(
    db: AsyncDatabase[dict[str, Any]],
    link_id: ObjectId,
    netid: str,
    new_status: str,
    *,
    session: AsyncClientSession | None = None,
) -> None:
    document = await get_unsafe_link_document(db, link_id, session=session)
    if document["status"] != "pending":
        raise InvalidStateChange
    result = await db.unsafe_links.update_one(
        {"_id": link_id, "status": "pending"},
        security_status_update("pending", netid, new_status),
        session=session,
    )
    if result.matched_count != 1:
        await get_unsafe_link_document(db, link_id, session=session)
        raise InvalidStateChange


async def reject_link(db: AsyncDatabase[dict[str, Any]], netid: str, link_id: ObjectId) -> None:
    await review_link(db, link_id, netid, "denied")


async def promote_link(
    db: AsyncDatabase[dict[str, Any]],
    netid: str,
    link_id: ObjectId,
    settings: Settings,
    logger: logging.Logger,
    *,
    route_paths: tuple[str, ...],
) -> ObjectId:
    from shrunk.client.links_async import create_link

    async def transaction(session: AsyncClientSession) -> ObjectId:
        document = await get_unsafe_link_document(db, link_id, session=session)
        await review_link(db, link_id, netid, "approved", session=session)
        identifier, _alias = await create_link(
            db,
            document["title"],
            document["long_url"],
            document["alias"],
            document.get("expiration_time"),
            document["owner"],
            document["creator_ip"],
            settings,
            logger,
            route_paths=route_paths,
            domain=document.get("domain", ""),
            editors=document.get("editors", []),
            viewers=document.get("viewers", []),
            bypass_security_measures=True,
            is_tracking_pixel_link=document.get("is_tracking_pixel_link", False),
            extension="",
            created_using_api=document.get("created_using_api", False),
            session=session,
            final_alias=True,
        )
        await db.urls.update_one({"_id": identifier}, {"$set": pending_link_metadata(document)}, session=session)
        return identifier

    async with db.client.start_session() as session:
        return await session.with_transaction(
            transaction,
            read_concern=ReadConcern("snapshot"),
            write_concern=WriteConcern("majority"),
            read_preference=ReadPreference.PRIMARY,
        )
