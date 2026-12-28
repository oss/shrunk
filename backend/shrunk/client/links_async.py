"""Native async link operations with existing database semantics."""

from typing import Any, cast
from collections.abc import AsyncGenerator, Collection
import secrets
import logging
import re
from datetime import datetime, timezone
from shrunk.settings import Settings
from bson import ObjectId
from shrunk.client.orgs import org_summary_pipeline
from shrunk.client.orgs_async import get_organization, get_user_organizations
from shrunk.client.exceptions import (
    NoSuchObjectException,
    OrgOwnedLinkNotSupported,
    NotUserOrOrg,
    InvalidACL,
    BadAliasException,
    BadLongURLException,
    SecurityRiskDetected,
    LinkIsPendingOrRejected,
)
from shrunk.client.users_async import valid_netid
from shrunk.client.links import access_request_mail
from shrunk.client.links import link_geoip_pipeline
from shrunk.client.link_policy import (
    access_request_acl_additions,
    accessible_links_query,
    generate_unique_key,
    link_edit_access_query,
    link_view_access_query,
    may_bulk_edit,
    may_bulk_own,
    may_bulk_transfer,
    pending_access_requests_pipeline,
    public_link_patch_fields,
)
from shrunk.client import aggregations
from shrunk.client.security_async import security_risk_detected
from shrunk.util.stats import BrowserStats, anonymized_visit
from pymongo.errors import BulkWriteError, DuplicateKeyError, ExecutionTimeout
from werkzeug.exceptions import BadRequest, ServiceUnavailable
from pymongo import ReadPreference
from pymongo.collation import Collation
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern
from pymongo.asynchronous.client_session import AsyncClientSession
from shrunk.client.exceptions import BulkLinkValidationError
from shrunk.util.ldap import query_given_name
from shrunk.util.mail import Mail
from starlette.concurrency import run_in_threadpool
from pymongo.asynchronous.database import AsyncDatabase
from shrunk.util.string import canonical_destination, domain_matches, get_domain, valid_destination


async def long_url_is_blocked(db: AsyncDatabase[dict[str, Any]], long_url: str) -> bool:
    if not valid_destination(long_url):
        return True
    if await db.phishTank.find_one({"url": long_url.rstrip()}):
        return True
    domain = get_domain(long_url)
    if not domain:
        return True
    grants = db.grants.find({"role": "blocked_url"}, {"entity": 1}).batch_size(100).max_time_ms(30000)
    async with grants:
        async for grant in grants:
            if domain_matches(domain, grant.get("entity", "")):
                return True
    return False


async def get_overall_visits(
    db: AsyncDatabase[dict[str, Any]], link_id: ObjectId, source: str | None
) -> dict[str, Any]:
    info = await get_link_info(db, link_id)
    if source:
        query = {"link_id": link_id, "source": source}
        total = await db.visits.count_documents(query, maxTimeMS=30000)
        cursor = await db.visits.aggregate(
            [
                {"$match": query},
                {"$group": {"_id": "$tracking_id"}},
                {"$count": "count"},
            ],
            allowDiskUse=True,
            maxTimeMS=30000,
        )
        counts = await cursor.to_list()
        return {"total_visits": total, "unique_visits": counts[0]["count"] if counts else 0}
    return {"total_visits": info["visits"], "unique_visits": info.get("unique_visits", 0)}


async def get_visits(
    db: AsyncDatabase[dict[str, Any]], link_id: ObjectId, source: str | None = None, *, mid: Any = None, uid: Any = None
) -> list[dict[str, Any]]:
    return await db.visits.find(visits_query(link_id, source, mid=mid, uid=uid)).to_list()


EXPORT_BATCH_SIZE = 1000
EXPORT_FIELDS = {
    "_id": 0,
    **{
        field: 1
        for field in (
            "link_id",
            "alias",
            "source_ip",
            "user_agent",
            "referer",
            "state_code",
            "country_code",
            "time",
            "mid",
            "uid",
        )
    },
}


async def visitor_ids_for(db: AsyncDatabase[dict[str, Any]], ips: set[str]) -> dict[str, ObjectId]:
    """Opaque per-IP visitor ids, allocating any that are missing, in at most three queries."""

    async def lookup(wanted: set[str]) -> dict[str, ObjectId]:
        cursor = db.visitors.find({"ip": {"$in": list(wanted)}}, {"ip": 1})
        return {visitor["ip"]: visitor["_id"] async for visitor in cursor}

    found = await lookup(ips)
    missing = ips - found.keys()
    if missing:
        try:
            await db.visitors.insert_many([{"ip": ip} for ip in missing], ordered=False)
        except BulkWriteError as error:
            # A concurrent export can allocate the same IPs first (unique index on ip); anything else is real.
            details = error.details
            if details.get("writeConcernErrors") or any(e.get("code") != 11000 for e in details["writeErrors"]):
                raise
        found.update(await lookup(missing))
    return found


async def anonymized_visit_batches(
    db: AsyncDatabase[dict[str, Any]], query: dict[str, Any]
) -> AsyncGenerator[list[dict[str, Any]], None]:
    """Export rows for `query`, a batch at a time so visitor ids cost a few queries per batch, not one per visit."""
    # No maxTimeMS: on a find cursor it bounds the whole export, cutting a large download off part way through.
    cursor = db.visits.find(query, EXPORT_FIELDS).batch_size(EXPORT_BATCH_SIZE)
    batch: list[dict[str, Any]] = []
    async with cursor:
        async for visit in cursor:
            batch.append(visit)
            if len(batch) == EXPORT_BATCH_SIZE:
                yield await _anonymized(db, batch)
                batch = []
    if batch:
        yield await _anonymized(db, batch)


async def _anonymized(db: AsyncDatabase[dict[str, Any]], visits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # Legacy visits without a source IP share one opaque visitor instead of ending the export with a KeyError.
    ips = [str(visit.get("source_ip", "")) for visit in visits]
    ids = await visitor_ids_for(db, set(ips))
    return [anonymized_visit(visit, ids[ip]) for visit, ip in zip(visits, ips)]


def visits_query(link_id: ObjectId, source: str | None = None, *, mid: Any = None, uid: Any = None) -> dict[str, Any]:
    query: dict[str, Any] = {"link_id": link_id}
    if source is not None:
        query["source"] = source
    for field, value in (("mid", mid), ("uid", uid)):
        if value is not None:
            query[field] = {"$in": value} if isinstance(value, list) else value
    return query


async def get_geoip_stats(
    db: AsyncDatabase[dict[str, Any]],
    link_id: ObjectId,
    source: str | None,
    time_range: tuple[datetime, datetime] | None = None,
) -> dict[str, Any]:
    pipeline = link_geoip_pipeline(link_id, source=source, time_range=time_range)
    rows = await (await db.visits.aggregate(pipeline, maxTimeMS=30000)).to_list()
    return rows[0]


async def period_visit_counts(
    db: AsyncDatabase[dict[str, Any]], link_id: ObjectId, time_range: tuple[datetime, datetime]
) -> dict[str, int]:
    """Visits, and distinct visitors, to the link within ``time_range``."""
    pipeline: list[dict[str, Any]] = [
        {"$match": {"link_id": link_id, "time": {"$gte": time_range[0], "$lte": time_range[1]}}},
        {"$group": {"_id": "$tracking_id", "visits": {"$sum": 1}}},
        {"$group": {"_id": None, "total_visits": {"$sum": "$visits"}, "unique_visits": {"$sum": 1}}},
    ]
    rows = await (await db.visits.aggregate(pipeline, allowDiskUse=True, maxTimeMS=30000)).to_list()
    return (
        {"total_visits": rows[0]["total_visits"], "unique_visits": rows[0]["unique_visits"]}
        if rows
        else {
            "total_visits": 0,
            "unique_visits": 0,
        }
    )


async def get_daily_visits(
    db: AsyncDatabase[dict[str, Any]],
    link_id: ObjectId,
    date_range: tuple[datetime, datetime],
    source: str | None,
) -> list[dict[str, Any]]:
    query: dict[str, Any] = {"link_id": link_id}
    if source:
        query["source"] = source
    # Every visit of the link, not just the range: first-time visitors are new to the link, not to the range.
    # ponytail: scans the link's whole history; store each visitor's first visit if busy links get slow.
    pipeline: list[dict[str, Any]] = [{"$match": query}, *aggregations.visits_aggregation(*date_range)]
    return await (await db.visits.aggregate(pipeline, allowDiskUse=True, maxTimeMS=30000)).to_list()


async def browser_stats(
    db: AsyncDatabase[dict[str, Any]],
    link_id: ObjectId,
    source: str | None,
    time_range: tuple[datetime, datetime] | None = None,
) -> BrowserStats:
    """Browser, platform and referrer counts over the link's visits (within ``time_range``, if given)."""
    query = visits_query(link_id, source)
    if time_range is not None:
        query["time"] = {"$gte": time_range[0], "$lte": time_range[1]}
    cursor = db.visits.find(query, {"user_agent": 1, "referer": 1}).batch_size(250).max_time_ms(30000)
    stats = BrowserStats()
    batch: list[dict[str, Any]] = []
    try:
        async for visit in cursor:
            batch.append(visit)
            if len(batch) == 250:
                await run_in_threadpool(stats.add, batch)
                batch.clear()
    finally:
        await cursor.close()
    if batch:
        await run_in_threadpool(stats.add, batch)
    return stats


async def viewable_links(
    db: AsyncDatabase[dict[str, Any]], link_ids: list[ObjectId], netid: str, is_admin: bool
) -> dict[ObjectId, dict[str, Any]]:
    """The requested links ``netid`` may view, by id: the ``may_view`` rule, minus deleted links for non-admins.

    Deleted links are hidden as ``GET /link/{id}`` hides them, since the export includes title and destination.
    """
    query: dict[str, Any] = {"_id": {"$in": link_ids}}
    if not is_admin:
        orgs = await (await db.organizations.aggregate(org_summary_pipeline(netid, True))).to_list()
        query = {
            **link_view_access_query({"$in": link_ids}, netid, [org["id"] for org in orgs]),
            "deleted": {"$ne": True},
        }
    return {link["_id"]: link async for link in db.urls.find(query)}


async def alias_is_duplicate(db: AsyncDatabase[dict[str, Any]], alias: str, is_tracking_pixel: bool) -> bool:
    if not isinstance(alias, str) or not 1 <= len(alias) <= 256:
        raise BadRequest("Alias must contain between 1 and 256 characters.")
    try:
        return (
            await db.urls.find_one(
                {
                    "$or": [
                        {"is_tracking_pixel_link": {"$exists": False}},
                        {"is_tracking_pixel_link": is_tracking_pixel},
                    ],
                    "alias": alias,
                    "deleted": False,
                },
                collation=Collation("en", strength=2),
                max_time_ms=1000,
            )
            is not None
        )
    except ExecutionTimeout as error:
        raise ServiceUnavailable("Alias validation timed out. Please try again.") from error


def alias_is_reserved(alias: str, route_paths: Collection[str]) -> bool:
    return any(alias in path for path in route_paths)


async def get_link_info(
    db: AsyncDatabase[dict[str, Any]], link_id: ObjectId, is_tracking_pixel: bool | None = None
) -> dict[str, Any]:
    query: dict[str, Any] = {"_id": link_id}
    if is_tracking_pixel is not None:
        if is_tracking_pixel:
            query["is_tracking_pixel_link"] = True
        else:
            query["$or"] = [{"is_tracking_pixel_link": False}, {"is_tracking_pixel_link": {"$exists": False}}]
    link = await db.urls.find_one(query)
    if link is None:
        raise NoSuchObjectException
    return link


async def get_owner(db: AsyncDatabase[dict[str, Any]], link_id: ObjectId) -> dict[str, Any]:
    link = await get_link_info(db, link_id)
    owner = link["owner"]
    if owner["type"] == "org":
        org = await get_organization(db, ObjectId(owner["_id"]))
        if org is None:
            raise NoSuchObjectException
        return {"_id": owner["_id"], "type": "org", "org_name": org["name"]}
    return cast(dict[str, Any], owner)


async def get_public_org_links(
    db: AsyncDatabase[dict[str, Any]], org_id: ObjectId, is_tracking_pixel: bool = False
) -> list[dict[str, Any]]:
    return [link async for link in iter_public_org_links(db, org_id, is_tracking_pixel)]


def public_org_links_query(org_id: ObjectId, is_tracking_pixel: bool = False) -> dict[str, Any]:
    return {
        "owner._id": org_id,
        "is_tracking_pixel_link": is_tracking_pixel,
        "deleted": False,
        "alias": {"$not": {"$regex": "^who-"}},
    }


async def iter_public_org_links(
    db: AsyncDatabase[dict[str, Any]], org_id: ObjectId, is_tracking_pixel: bool = False
) -> AsyncGenerator[dict[str, Any], None]:
    cursor = db.urls.find(public_org_links_query(org_id, is_tracking_pixel)).batch_size(250)
    try:
        async for link in cursor:
            yield await public_link_document(db, link)
    finally:
        await cursor.close()


async def public_link_document(db: AsyncDatabase[dict[str, Any]], link: dict[str, Any]) -> dict[str, Any]:
    return {
        "_id": link["_id"],
        "title": link["title"],
        "long_url": link["long_url"],
        "owner": await get_owner(db, link["_id"]),
        "created_time": link["timeCreated"],
        "expiration_time": link.get("expiration_time"),
        "domain": link.get("domain"),
        "alias": link["alias"],
        "deleted": link.get("deleted", False),
        "deletion_info": {"deleted_by": link.get("deleted_by"), "delete_time": link.get("deleted_time")},
        "editors": link.get("editors", []),
        "viewers": link.get("viewers", []),
        "is_tracking_pixel_link": link.get("is_tracking_pixel_link", False),
        "visits": link.get("visits", 0),
        "unique_visits": link.get("unique_visits", 0),
    }


async def get_public_link(
    db: AsyncDatabase[dict[str, Any]], link_id: ObjectId, is_tracking_pixel: bool
) -> dict[str, Any]:
    return await public_link_document(db, await get_link_info(db, link_id, is_tracking_pixel))


async def get_link_info_by_alias(db: AsyncDatabase[dict[str, Any]], alias: str) -> dict[str, Any] | None:
    return await db.urls.find_one({"alias": alias, "deleted": False})


async def may_edit(db: AsyncDatabase[dict[str, Any]], link_id: ObjectId, netid: str, is_admin: bool) -> bool:
    if is_admin:
        return True
    orgs = await (await db.organizations.aggregate(org_summary_pipeline(netid, True))).to_list()
    ids = [org["id"] for org in orgs]
    return await db.urls.find_one(link_edit_access_query(link_id, netid, ids)) is not None


async def may_view(db: AsyncDatabase[dict[str, Any]], link_id: ObjectId, netid: str) -> bool:
    orgs = await (await db.organizations.aggregate(org_summary_pipeline(netid, True))).to_list()
    ids = [org["id"] for org in orgs]
    return await db.urls.find_one(link_view_access_query(link_id, netid, ids)) is not None


async def may_transfer(db: AsyncDatabase[dict[str, Any]], link_id: ObjectId, netid: str, is_admin: bool) -> bool:
    link = await db.urls.find_one({"_id": link_id, "deleted": False})
    if link is None:
        return False
    if is_admin:
        return True
    owner = link["owner"]
    organizations = set()
    if (
        owner["type"] == "org"
        and await db.organizations.find_one({"_id": ObjectId(owner["_id"]), "deleted": False, "members.netid": netid})
        is not None
    ):
        organizations.add(ObjectId(owner["_id"]))
    return may_bulk_transfer(link, netid, organizations)


async def is_owner(db: AsyncDatabase[dict[str, Any]], link_id: ObjectId, netid: str) -> bool:
    link = await get_link_info(db, link_id)
    owner = link["owner"]
    organization_ids = set()
    if (
        owner["type"] == "org"
        and await db.organizations.find_one(
            {
                "_id": ObjectId(owner["_id"]),
                "deleted": False,
                "members": {"$elemMatch": {"netid": netid, "role": "admin"}},
            }
        )
        is not None
    ):
        organization_ids.add(ObjectId(owner["_id"]))
    return may_bulk_own(link, netid, organization_ids)


async def delete_link(db: AsyncDatabase[dict[str, Any]], link_id: ObjectId, deleted_by: str) -> None:
    result = await db.urls.update_one(
        {"_id": link_id, "deleted": False},
        {"$set": {"deleted": True, "deleted_by": deleted_by, "deleted_time": datetime.now(timezone.utc)}},
    )
    if result.modified_count != 1:
        raise NoSuchObjectException


CLEAR_VISITS_BATCH_SIZE = 500


async def clear_visits(db: AsyncDatabase[dict[str, Any]], link_id: ObjectId) -> None:
    # A fixed boundary prevents new traffic from keeping a clear request alive indefinitely.
    last = await db.visits.find_one({"link_id": link_id}, {"_id": 1}, sort=[("_id", -1)])
    cutoff = last["_id"] if last else None

    async def transaction(session: AsyncClientSession) -> bool:
        # Serialize each bounded batch with record_visit before reading its snapshot.
        await db.urls.update_one({"_id": link_id}, {"$inc": {"visits": 0}}, session=session)
        batch = (
            await db.visits.find(
                {"link_id": link_id, "_id": {"$lte": cutoff}},
                {"tracking_id": 1},
                session=session,
            )
            .limit(CLEAR_VISITS_BATCH_SIZE)
            .to_list()
            if cutoff is not None
            else []
        )
        if not batch:
            if await db.visits.find_one({"link_id": link_id}, {"_id": 1}, session=session) is None:
                await db.urls.update_one({"_id": link_id}, {"$set": {"visits": 0, "unique_visits": 0}}, session=session)
            return False
        await db.visits.delete_many({"_id": {"$in": [row["_id"] for row in batch]}}, session=session)
        identities = {row.get("tracking_id") for row in batch}
        remaining = await db.visits.distinct(
            "tracking_id", {"link_id": link_id, "tracking_id": {"$in": list(identities)}}, session=session
        )
        await db.urls.update_one(
            {"_id": link_id},
            {"$inc": {"visits": -len(batch), "unique_visits": -len(identities - set(remaining))}},
            session=session,
        )
        return True

    async with db.client.start_session() as session:
        while await session.with_transaction(
            transaction,
            read_concern=ReadConcern("snapshot"),
            write_concern=WriteConcern("majority"),
            read_preference=ReadPreference.PRIMARY,
        ):
            pass
    # This legacy collection is no longer consulted by record_visit.
    await db.link_visitors.delete_many({"link_id": link_id})


async def record_visit(db: AsyncDatabase[dict[str, Any]], visit: dict[str, Any]) -> None:
    async def transaction(session: AsyncClientSession) -> None:
        # Serialize visits and clearing on the URL before checking visit history.
        result = await db.urls.update_one({"_id": visit["link_id"]}, {"$inc": {"visits": 1}}, session=session)
        if result.matched_count != 1:
            raise NoSuchObjectException
        identity = {"link_id": visit["link_id"], "tracking_id": visit["tracking_id"]}
        if await db.visits.find_one(identity, {"_id": 1}, session=session) is None:
            await db.urls.update_one({"_id": visit["link_id"]}, {"$inc": {"unique_visits": 1}}, session=session)
        await db.visits.insert_one(visit, session=session)

    async with db.client.start_session() as session:
        await session.with_transaction(
            transaction,
            read_concern=ReadConcern("snapshot"),
            write_concern=WriteConcern("majority"),
            read_preference=ReadPreference.PRIMARY,
        )


async def remove_expiration_time(db: AsyncDatabase[dict[str, Any]], link_id: ObjectId) -> None:
    result = await db.urls.update_one({"_id": link_id}, {"$set": {"expiration_time": None}})
    if result.matched_count != 1:
        raise NoSuchObjectException


async def active_request_exists(db: AsyncDatabase[dict[str, Any]], link_id: ObjectId, netid: str) -> bool:
    return (
        await db.access_requests.find_one(
            {
                "link_id": link_id,
                "requesting_netid": netid,
                "state": "pending",
            }
        )
        is not None
    )


async def cancel_request_edit_access(db: AsyncDatabase[dict[str, Any]], link_id: ObjectId, netid: str) -> None:
    await db.access_requests.delete_many({"link_id": link_id, "requesting_netid": netid})


async def request_edit_access(
    db: AsyncDatabase[dict[str, Any]],
    mail: Mail,
    link_id: ObjectId,
    netid: str,
    settings: Settings,
    logger: logging.Logger,
    root_url: str,
) -> None:
    link = await get_link_info(db, link_id)
    if link["owner"]["type"] != "netid":
        raise OrgOwnedLinkNotSupported
    token = secrets.token_bytes(16)
    await db.access_requests.insert_one(
        {
            "token": token,
            "link_id": link_id,
            "requesting_netid": netid,
            "state": "pending",
            "created_at": datetime.now(timezone.utc),
            "resolved_at": None,
        }
    )
    owner = link["owner"]["_id"]
    given_name = await run_in_threadpool(query_given_name, owner, settings=settings, logger=logger)
    url = f"{root_url}api/core/access_request/{token.hex()}"
    message = access_request_mail(link, netid, owner, given_name, url + "/accept", url + "/deny")
    await run_in_threadpool(mail.send_mail, **message)


async def assert_valid_acl_entry(
    db: AsyncDatabase[dict[str, Any]],
    acl: str,
    entry: dict[str, Any],
    settings: Settings,
    logger: logging.Logger,
) -> None:
    target, kind = entry["_id"], entry["type"]
    if kind == "org":
        try:
            ObjectId(target)
        except Exception as error:
            raise NotUserOrOrg(f"{target} is not a valid {kind}. can't add to {acl}") from error
    if (kind == "netid" and not await valid_netid(db, target, settings, logger)) or (
        kind == "org" and not await get_organization(db, ObjectId(target))
    ):
        raise NotUserOrOrg(f"{target} is not a valid {kind}. can't add to {acl}")


async def check_link_exists(
    db: AsyncDatabase[dict[str, Any]],
    long_url: str,
    owner: dict[str, Any],
    settings: Settings,
    logger: logging.Logger,
) -> tuple[ObjectId, str]:
    await assert_valid_acl_entry(db, "owner", owner, settings, logger)
    result = await db.urls.find_one(
        {
            "long_url": long_url,
            "owner.type": owner["type"],
            "owner._id": owner["_id"],
            "deleted": False,
            "is_tracking_pixel_link": False,
            "$or": [{"expiration_time": {"$gt": datetime.now(timezone.utc)}}, {"expiration_time": None}],
        }
    )
    if result:
        return result["_id"], result["alias"]
    raise NoSuchObjectException


async def modify_acl(
    db: AsyncDatabase[dict[str, Any]],
    link_id: ObjectId,
    entry: dict[str, Any],
    add: bool,
    acl: str,
    settings: Settings,
    logger: logging.Logger,
) -> None:
    info = await get_link_info(db, link_id)
    if entry["_id"] == info["owner"]["_id"] and entry["type"] == info["owner"]["type"]:
        return
    if acl not in ("editors", "viewers"):
        raise InvalidACL("acl to modify must be in ['editors', 'viewers']")
    await assert_valid_acl_entry(db, acl, entry, settings, logger)
    change = {acl: entry}
    if acl == "editors" and add:
        change["viewers"] = entry
    if acl == "viewers" and not add:
        change["editors"] = entry
    await db.urls.update_one({"_id": link_id}, {("$addToSet" if add else "$pull"): change})


async def _validate_bulk_links(
    db: AsyncDatabase[dict[str, Any]],
    link_ids: list[ObjectId],
    original_ids: list[str],
    netid: str,
    permission: str,
    session: AsyncClientSession,
) -> list[dict[str, Any]]:
    user = await db.users.find_one({"netid": netid}, session=session) or {}
    admin = any(role.get("role") == "admin" for role in user.get("roles", []))
    organizations = await db.organizations.find({"members.netid": netid, "deleted": False}, session=session).to_list()
    member_ids = {org["_id"] for org in organizations}
    admin_ids = {
        org["_id"]
        for org in organizations
        if any(member.get("netid") == netid and member.get("role") == "admin" for member in org.get("members", []))
    }
    documents = await db.urls.find({"_id": {"$in": link_ids}}, session=session).to_list()
    by_id = {link["_id"]: link for link in documents}
    links, failed = [], []
    for object_id, original_id in zip(link_ids, original_ids):
        link = by_id.get(object_id)
        allowed = False
        if link is not None and not link.get("deleted", False):
            if permission == "edit":
                allowed = admin or may_bulk_edit(link, netid, member_ids)
            elif permission == "transfer":
                allowed = admin or may_bulk_transfer(link, netid, member_ids)
            else:
                allowed = admin or may_bulk_own(link, netid, admin_ids)
        if allowed:
            assert link is not None
            links.append(link)
        else:
            failed.append(original_id)
    if failed:
        raise BulkLinkValidationError(failed)
    return links


async def modify_acl_bulk(
    db: AsyncDatabase[dict[str, Any]],
    link_ids: list[ObjectId],
    original_ids: list[str],
    netid: str,
    entry: dict[str, Any],
    add: bool,
    acl: str,
    settings: Settings,
    logger: logging.Logger,
) -> None:
    if acl not in {"editors", "viewers"}:
        raise InvalidACL("acl to modify must be editors or viewers")
    await assert_valid_acl_entry(db, acl, entry, settings, logger)

    async def transaction(session: AsyncClientSession) -> None:
        if (
            entry["type"] == "org"
            and await db.organizations.find_one(
                {"_id": entry["_id"], "deleted": False},
                session=session,
            )
            is None
        ):
            raise NotUserOrOrg("collaborator is not an active organization")
        links = await _validate_bulk_links(db, link_ids, original_ids, netid, "edit", session)
        change = {acl: entry}
        if acl == "editors" and add:
            change["viewers"] = entry
        if acl == "viewers" and not add:
            change["editors"] = entry
        for link in links:
            if entry["_id"] == link["owner"]["_id"] and entry["type"] == link["owner"]["type"]:
                continue
            await db.urls.update_one({"_id": link["_id"]}, {"$addToSet" if add else "$pull": change}, session=session)

    async with db.client.start_session() as session:
        await session.with_transaction(
            transaction,
            read_concern=ReadConcern("snapshot"),
            write_concern=WriteConcern("majority"),
            read_preference=ReadPreference.PRIMARY,
        )


async def transfer_bulk(
    db: AsyncDatabase[dict[str, Any]],
    link_ids: list[ObjectId],
    original_ids: list[str],
    netid: str,
    owner: dict[str, Any],
    *,
    changes: dict[str, Any] | None = None,
) -> None:
    if changes and not changes.keys() <= {"title", "long_url", "expiration_time", "alias"}:
        raise ValueError("Unsupported link fields in transfer")

    async def transaction(session: AsyncClientSession) -> None:
        if owner["type"] == "netid" and await db.users.find_one(
            {"netid": owner["_id"], "roles.role": "guest"}, session=session
        ):
            raise NotUserOrOrg("guest users cannot own links")
        if owner["type"] == "org":
            user = await db.users.find_one({"netid": netid}, session=session) or {}
            query = {"_id": owner["_id"], "deleted": False}
            if not any(role.get("role") == "admin" for role in user.get("roles", [])):
                query["members.netid"] = netid
            if await db.organizations.find_one(query, session=session) is None:
                raise NotUserOrOrg("new owner is not an active organization available to this user")
        links = await _validate_bulk_links(db, link_ids, original_ids, netid, "transfer", session)
        timestamp = datetime.now(timezone.utc)
        for link in links:
            previous_owner = link["owner"]
            update: dict[str, Any] = {
                "$set": {**(changes or {}), "owner": owner},
                "$push": {"ownership_transfer_history": {"from": previous_owner, "to": owner, "timestamp": timestamp}},
            }
            if previous_owner["type"] == "org":
                update["$addToSet"] = {"editors": previous_owner, "viewers": previous_owner}
            await db.urls.update_one({"_id": link["_id"]}, update, session=session)
            await db.urls.update_one(
                {"_id": link["_id"]},
                {
                    "$pull": {
                        "editors": {"_id": owner["_id"], "type": owner["type"]},
                        "viewers": {"_id": owner["_id"], "type": owner["type"]},
                    }
                },
                session=session,
            )

    async with db.client.start_session() as session:
        await session.with_transaction(
            transaction,
            read_concern=ReadConcern("snapshot"),
            write_concern=WriteConcern("majority"),
            read_preference=ReadPreference.PRIMARY,
        )


async def delete_bulk_transactional(
    db: AsyncDatabase[dict[str, Any]],
    link_ids: list[ObjectId],
    original_ids: list[str],
    netid: str,
) -> None:
    async def transaction(session: AsyncClientSession) -> None:
        links = await _validate_bulk_links(db, link_ids, original_ids, netid, "owner", session)
        result = await db.urls.update_many(
            {"_id": {"$in": [link["_id"] for link in links]}, "deleted": False},
            {"$set": {"deleted": True, "deleted_by": netid, "deleted_time": datetime.now(timezone.utc)}},
            session=session,
        )
        if result.modified_count != len(links):
            raise BulkLinkValidationError(original_ids)

    async with db.client.start_session() as session:
        await session.with_transaction(
            transaction,
            read_concern=ReadConcern("snapshot"),
            write_concern=WriteConcern("majority"),
            read_preference=ReadPreference.PRIMARY,
        )


async def _api_link_prefix(
    db: AsyncDatabase[dict[str, Any]],
    owner: dict[str, Any],
    settings: Settings,
    *,
    created_using_api: bool,
    created_with_super_token: bool,
) -> str | None:
    if created_using_api and owner["type"] == "org":
        organization = await get_organization(db, ObjectId(owner["_id"]))
        if organization is None:
            raise NoSuchObjectException
        if not created_with_super_token:
            return cast(str, organization["name"]).replace(" ", "")
    return "who" if created_using_api and created_with_super_token else None


async def _validate_link_acl(
    db: AsyncDatabase[dict[str, Any]],
    viewers: list[dict[str, Any]],
    editors: list[dict[str, Any]],
    settings: Settings,
    logger: logging.Logger,
) -> None:
    for entry in viewers + editors:
        if entry["type"] == "org":
            try:
                entry["_id"] = ObjectId(entry["_id"])
            except Exception as error:
                raise NotUserOrOrg from error
    for acl, entries in (("viewers", viewers), ("editors", editors)):
        for entry in entries:
            await assert_valid_acl_entry(db, acl, entry, settings, logger)


async def _resolve_link_alias(
    db: AsyncDatabase[dict[str, Any]],
    alias: str | None,
    extension: str,
    prefix: str | None,
    route_paths: Collection[str],
    *,
    final_alias: bool,
) -> str:
    if alias is None:
        while True:
            alias = generate_unique_key() + extension
            if prefix:
                alias = prefix + "-" + alias
            if not alias_is_reserved(alias, route_paths) and not await alias_is_duplicate(db, alias, bool(extension)):
                return alias
    if not final_alias:
        alias = alias.lower()
        if prefix is not None:
            alias = prefix + "-" + alias
    if (
        not re.fullmatch(r"^[a-zA-Z0-9_\-\.]+$", alias)
        or alias_is_reserved(alias, route_paths)
        or await alias_is_duplicate(db, alias, False)
    ):
        raise BadAliasException
    return alias


async def create_link(
    db: AsyncDatabase[dict[str, Any]],
    title: str,
    long_url: str,
    alias: str | None,
    expiration_time: datetime | None,
    owner: dict[str, Any],
    creator_ip: str,
    settings: Settings,
    logger: logging.Logger,
    *,
    route_paths: Collection[str],
    domain: str,
    editors: list[dict[str, Any]],
    viewers: list[dict[str, Any]],
    bypass_security_measures: bool,
    is_tracking_pixel_link: bool,
    extension: str,
    created_using_api: bool = False,
    created_with_super_token: bool = False,
    session: AsyncClientSession | None = None,
    final_alias: bool = False,
) -> tuple[ObjectId, str]:
    if await long_url_is_blocked(db, long_url):
        raise BadLongURLException
    await assert_valid_acl_entry(db, "owner", owner, settings, logger)
    prefix = await _api_link_prefix(
        db,
        owner,
        settings,
        created_using_api=created_using_api,
        created_with_super_token=created_with_super_token,
    )
    await _validate_link_acl(db, viewers, editors, settings, logger)
    alias = await _resolve_link_alias(db, alias, extension, prefix, route_paths, final_alias=final_alias)
    document = {
        "title": title,
        "alias": alias,
        "long_url": long_url,
        "timeCreated": datetime.now(timezone.utc),
        "visits": 0,
        "unique_visits": 0,
        "deleted": False,
        "creator_ip": creator_ip,
        "expiration_time": expiration_time,
        "owner": owner,
        "domain": domain,
        "viewers": viewers,
        "editors": editors,
        "is_tracking_pixel_link": is_tracking_pixel_link,
        "created_using_api": created_using_api,
    }
    if is_tracking_pixel_link:
        document["is_trackingpixel_legacy_endpoint"] = False
    if not bypass_security_measures and await security_risk_detected(db, long_url, settings, logger):
        if not await db.unsafe_links.find_one({"long_url": long_url}):
            await db.unsafe_links.insert_one(
                {
                    **document,
                    "canonical_url": canonical_destination(long_url),
                    "status": "pending",
                    "netid_of_last_modifier": None,
                }
            )
        raise SecurityRiskDetected
    try:
        result = await db.urls.insert_one(document, session=session)
    except DuplicateKeyError as error:
        raise BadAliasException from error
    return result.inserted_id, alias


async def create_public_link(
    db: AsyncDatabase[dict[str, Any]],
    title: str,
    long_url: str,
    alias: str | None,
    expiration_time: datetime | None,
    owner: dict[str, Any],
    creator_ip: str,
    settings: Settings,
    logger: logging.Logger,
    *,
    route_paths: Collection[str],
    created_with_super_token: bool,
    check_existing: bool = False,
    is_tracking_pixel: bool = False,
    extension: str = "",
) -> tuple[ObjectId, str, bool]:
    if not valid_destination(long_url):
        raise BadLongURLException
    if check_existing:
        try:
            identifier, existing_alias = await check_link_exists(db, long_url, owner, settings=settings, logger=logger)
            return identifier, existing_alias, True
        except NoSuchObjectException:
            pass
    identifier, created_alias = await create_link(
        db,
        title,
        long_url,
        alias,
        expiration_time,
        owner,
        creator_ip,
        settings,
        logger,
        route_paths=route_paths,
        domain="",
        editors=[],
        viewers=[],
        bypass_security_measures=False,
        is_tracking_pixel_link=is_tracking_pixel,
        extension=extension,
        created_using_api=True,
        created_with_super_token=created_with_super_token,
    )
    return identifier, created_alias, False


async def modify_link(
    db: AsyncDatabase[dict[str, Any]],
    link_id: ObjectId,
    settings: Settings,
    logger: logging.Logger,
    *,
    route_paths: Collection[str],
    actor_netid: str,
    title: str | None = None,
    long_url: str | None = None,
    expiration_time: datetime | None = None,
    clear_expiration: bool = False,
    owner: dict[str, Any] | None = None,
    alias: str | None = None,
) -> None:
    if long_url is not None and await long_url_is_blocked(db, long_url):
        raise BadLongURLException
    if not clear_expiration and all(value is None for value in (title, long_url, expiration_time, owner, alias)):
        return
    if long_url is not None and await security_risk_detected(db, long_url, settings, logger):
        raise SecurityRiskDetected
    link = await get_link_info(db, link_id)
    if alias is not None:
        alias = alias.lower()
        if (
            not re.fullmatch(r"^[a-zA-Z0-9_\-\.]+$", alias)
            or alias_is_reserved(alias, route_paths)
            or await alias_is_duplicate(db, alias, link.get("is_tracking_pixel_link", False))
        ):
            raise BadAliasException
    fields: dict[str, Any] = {
        key: value
        for key, value in {
            "title": title,
            "long_url": long_url,
            "expiration_time": expiration_time,
            "alias": alias,
        }.items()
        if value is not None
    }
    if clear_expiration:
        fields["expiration_time"] = None
    if owner is not None:
        await assert_valid_acl_entry(db, "owner", owner, settings, logger)
        normalized_owner = {
            "type": owner["type"],
            "_id": ObjectId(owner["_id"]) if owner["type"] == "org" else owner["_id"],
        }
        await transfer_bulk(db, [link_id], [str(link_id)], actor_netid, normalized_owner, changes=fields)
        return
    result = await db.urls.update_one({"_id": link_id}, {"$set": fields})
    if result.matched_count != 1:
        raise NoSuchObjectException


async def public_user_links_query(db: AsyncDatabase[dict[str, Any]], netid: str) -> dict[str, Any]:
    organizations = await get_user_organizations(db, netid)
    return accessible_links_query(netid, [org["id"] for org in organizations])


async def iter_public_user_links(
    db: AsyncDatabase[dict[str, Any]], query: dict[str, Any]
) -> AsyncGenerator[dict[str, Any], None]:
    cursor = db.urls.find(query).batch_size(250).max_time_ms(30000)
    async with cursor:
        async for link in cursor:
            yield await public_link_document(db, link)


async def patch_public_link(db: AsyncDatabase, link_id: ObjectId, changes: dict[str, Any], deleted_by: str) -> None:
    query: dict[str, Any] = {
        "_id": link_id,
        "$or": [{"is_tracking_pixel_link": False}, {"is_tracking_pixel_link": {"$exists": False}}],
    }
    if "deleted" in changes:
        query["deleted"] = not changes["deleted"]
    result = await db.urls.update_one(query, {"$set": public_link_patch_fields(changes, deleted_by)})
    if result.matched_count != 1:
        raise NoSuchObjectException


async def iter_pending_access_requests(
    db: AsyncDatabase[dict[str, Any]], netid: str
) -> AsyncGenerator[dict[str, Any], None]:
    cursor = await db.urls.aggregate(pending_access_requests_pipeline(netid), batchSize=100, maxTimeMS=30000)
    async with cursor:
        async for row in cursor:
            yield row


async def check_access_request_permission(db: AsyncDatabase[dict[str, Any]], token: bytes, netid: str) -> bool:
    request = await db.access_requests.find_one({"token": token})
    if request is None:
        raise NoSuchObjectException
    link = await get_link_info(db, request["link_id"])
    return bool(link["owner"]["_id"] == netid and request["state"] == "pending")


async def resolve_access_request(db: AsyncDatabase[dict[str, Any]], token: bytes, accepted: bool) -> None:
    from pymongo import ReturnDocument

    async def transaction(session: AsyncClientSession) -> None:
        request = await db.access_requests.find_one_and_update(
            {"token": token, "state": "pending"},
            {"$set": {"state": "accepted" if accepted else "denied", "resolved_at": datetime.now(timezone.utc)}},
            return_document=ReturnDocument.BEFORE,
            session=session,
        )
        if request is None:
            if await db.access_requests.find_one({"token": token}, session=session) is None:
                raise NoSuchObjectException
            return
        if accepted:
            link = await db.urls.find_one({"_id": request["link_id"]}, session=session)
            if link is None:
                raise NoSuchObjectException
            additions = access_request_acl_additions(link, request["requesting_netid"])
            if additions:
                result = await db.urls.update_one(
                    {"_id": request["link_id"]}, {"$addToSet": additions}, session=session
                )
                if result.matched_count != 1:
                    raise NoSuchObjectException

    async with db.client.start_session() as session:
        await session.with_transaction(
            transaction,
            read_concern=ReadConcern("snapshot"),
            write_concern=WriteConcern("majority"),
            read_preference=ReadPreference.PRIMARY,
        )
