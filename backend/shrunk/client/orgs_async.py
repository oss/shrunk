"""Native async organization operations; existing queries and transaction rules are shared."""

from datetime import datetime, timezone
from bson import ObjectId
from typing import Awaitable, Callable, Optional, cast
import pymongo.errors
from shrunk.client.users import user_document
from shrunk.client.orgs import check_last_admin, org_summary_pipeline
from shrunk.client.exceptions import (
    GuestMembershipConflict,
    OrganizationCreationFailed,
)
from pymongo import ReadPreference
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.asynchronous.client_session import AsyncClientSession


async def get_user_organizations(db: AsyncDatabase, netid: str) -> list[dict]:
    cursor = await db.organizations.aggregate(org_summary_pipeline(netid, True))
    return await cursor.to_list()


async def delete_organization(db: AsyncDatabase, org_id: ObjectId, deleted_by: str) -> bool:
    """Delete an org

    :param org_id: The org ID
    :param deleted_by: The netid of the user requesting deletion

    :returns: Whether the org was successfully deleted
    """

    async def transaction(session: AsyncClientSession) -> bool:
        await db.urls.update_many(
            {"$or": [{"viewers._id": org_id}, {"editors._id": org_id}]},
            {"$pull": {"viewers": {"_id": org_id}, "editors": {"_id": org_id}}},
            session=session,
        )
        await db.urls.update_many(
            {"owner._id": org_id},
            {"$set": {"deleted": True, "deleted_by": deleted_by, "deleted_time": datetime.now(timezone.utc)}},
            session=session,
        )
        org = await db.organizations.find_one({"_id": org_id}, session=session)
        if org is None:
            return False
        for member in org["members"]:
            if member["role"] == "guest":
                await db.users.update_one(
                    {"netid": member["netid"]},
                    {"$pull": {"roles": {"role": "guest", "organization_id": org_id}}},
                    session=session,
                )
                if not await db.organizations.find_one(
                    {
                        "_id": {"$ne": org_id},
                        "deleted": False,
                        "members": {"$elemMatch": {"netid": member["netid"], "role": "guest"}},
                    },
                    session=session,
                ):
                    await db.browser_sessions.delete_many(
                        {"netid": member["netid"], "guest_only": True}, session=session
                    )
                await db.organizations.update_one(
                    {"_id": org_id}, {"$pull": {"members": {"netid": member["netid"]}}}, session=session
                )
        result = await db.organizations.update_one(
            {"_id": org_id, "deleted": False},
            {"$set": {"deleted": True, "deleted_by": deleted_by, "deleted_time": datetime.now(timezone.utc)}},
            session=session,
        )
        return result.modified_count == 1

    async with db.client.start_session() as session:
        return await session.with_transaction(transaction, read_preference=ReadPreference.PRIMARY)


async def get_organization(db: AsyncDatabase, org_id: ObjectId) -> dict | None:
    org = await db.organizations.find_one({"_id": org_id})
    if org is not None:
        for key in ("domains", "access_tokens"):
            if org.get(key) is None:
                org[key] = []
    return org


async def _lock_user(db: AsyncDatabase, netid: str, grantor: str, session: AsyncClientSession) -> None:
    """Write the user document so concurrent membership changes for this user conflict and retry.

    Snapshot transactions only detect write conflicts on the same document, and the two writers touch different
    organization documents, so this is the shared serialization point for guest exclusivity.
    """
    await db.users.update_one(
        {"netid": netid},
        {"$setOnInsert": user_document(netid, [], grantor), "$inc": {"_guest_membership_version": 1}},
        upsert=True,
        session=session,
    )


# A guest without facstaff is guest-only and limited to one active organization. Facstaff are independently
# eligible, so they are exempt and may hold the guest role in several organizations.
GUEST_ONLY = {"$all": ["guest"], "$nin": ["facstaff"]}


async def _require_guest_capacity(
    db: AsyncDatabase,
    netid: str,
    session: AsyncClientSession,
    *,
    grantor: str = "system",
    keep: ObjectId | None = None,
    allowed: int = 0,
) -> None:
    """Guest exclusivity, shared by every membership writer.

    Locks the user, then raises GuestMembershipConflict when this non-facstaff user is in more than ``allowed``
    active organizations other than ``keep``.
    """
    await _lock_user(db, netid, grantor, session)
    if await db.users.find_one({"netid": netid, "roles.role": "facstaff"}, session=session):
        return
    query: dict = {"members.netid": netid, "deleted": False}
    if keep is not None:
        query["_id"] = {"$ne": keep}
    if await db.organizations.count_documents(query, limit=allowed + 1, session=session) > allowed:
        raise GuestMembershipConflict


async def _grant_guest(
    db: AsyncDatabase,
    org_id: ObjectId,
    netid: str,
    grantor: str,
    session: AsyncClientSession,
    *,
    change_existing: bool = False,
) -> bool:
    org = await db.organizations.find_one({"_id": org_id}, session=session)
    if org is None:
        return False
    if change_existing:
        check_last_admin(org, netid, "guest")
        if not any((member["netid"] == netid for member in org.get("members", []))):
            return False
    await _require_guest_capacity(db, netid, session, grantor=grantor, keep=org_id if change_existing else None)
    if change_existing:
        result = await db.organizations.update_one(
            {"_id": org_id},
            {"$set": {"members.$[member].role": "guest"}},
            array_filters=[{"member.netid": netid}],
            session=session,
        )
    else:
        result = await db.organizations.update_one(
            {"_id": org_id, "members.netid": {"$ne": netid}},
            {"$push": {"members": {"netid": netid, "role": "guest", "timeCreated": datetime.now(timezone.utc)}}},
            session=session,
        )
    # Scope the grant to this organization. An unscoped (historical or independently granted) guest role is left as is.
    await db.users.update_one(
        {
            "netid": netid,
            "roles": {"$not": {"$elemMatch": {"role": "guest", "organization_id": {"$in": [None, org_id]}}}},
        },
        {"$push": {"roles": {**user_document(netid, "guest", grantor)["roles"][0], "organization_id": org_id}}},
        session=session,
    )
    return result.modified_count == 1


async def _run_membership_transaction(
    db: AsyncDatabase, transaction: Callable[[AsyncClientSession], Awaitable[bool]]
) -> bool:
    # Concurrent first-time upserts can raise DuplicateKeyError; retry the rolled-back transaction.
    for attempt in range(3):
        try:
            async with db.client.start_session() as session:
                return await session.with_transaction(transaction, read_preference=ReadPreference.PRIMARY)
        except pymongo.errors.DuplicateKeyError:
            if attempt == 2:
                raise
    raise RuntimeError("Membership transaction retry exhausted")


async def add_guest(
    db: AsyncDatabase, org_id: ObjectId, netid: str, grantor: str, *, change_existing: bool = False
) -> bool:
    return await _run_membership_transaction(
        db, lambda session: _grant_guest(db, org_id, netid, grantor, session, change_existing=change_existing)
    )


async def create_member(db: AsyncDatabase, org_id: ObjectId, netid: str, role: str = "member") -> bool:
    async def transaction(session: AsyncClientSession) -> bool:
        if await db.organizations.find_one({"_id": org_id, "members.netid": netid}, session=session):
            return False
        if role == "member":
            # Lock the user before reading their guest role, so a concurrent guest grant cannot invalidate the read.
            await _lock_user(db, netid, "system", session)
            if await db.users.find_one({"netid": netid, "roles.role": GUEST_ONLY}, session=session):
                return await _grant_guest(db, org_id, netid, "system", session)
        result = await db.organizations.update_one(
            {"_id": org_id, "members": {"$not": {"$elemMatch": {"netid": netid}}}},
            {"$addToSet": {"members": {"netid": netid, "role": role, "timeCreated": datetime.now(timezone.utc)}}},
            session=session,
        )
        return result.modified_count == 1

    return await _run_membership_transaction(db, transaction)


async def _change_member(db: AsyncDatabase, org_id: ObjectId, netid: str, role: Optional[str]) -> bool:

    async def transaction(session: AsyncClientSession) -> bool:
        org = await db.organizations.find_one({"_id": org_id}, session=session)
        if org is None:
            return False
        check_last_admin(org, netid, role)
        member = next((member for member in org.get("members", []) if member["netid"] == netid), None)
        if member is None:
            return False
        if role is None:
            update = {"$pull": {"members": {"netid": netid}}}
            result = await db.organizations.update_one({"_id": org_id}, update, session=session)
        else:
            result = await db.organizations.update_one(
                {"_id": org_id},
                {"$set": {"members.$[member].role": role}},
                array_filters=[{"member.netid": netid}],
                session=session,
            )
        if member["role"] == "guest" and role != "guest":
            # Only the grant this organization issued is revoked; other roles and unscoped guest grants stay.
            await db.users.update_one(
                {"netid": netid}, {"$pull": {"roles": {"role": "guest", "organization_id": org_id}}}, session=session
            )
            if not await db.organizations.find_one(
                {"members": {"$elemMatch": {"netid": netid, "role": "guest"}}, "deleted": False}, session=session
            ):
                await db.browser_sessions.delete_many({"netid": netid, "guest_only": True}, session=session)
        return result.modified_count == 1

    async with db.client.start_session() as session:
        return await session.with_transaction(transaction, read_preference=ReadPreference.PRIMARY)


async def create_organization(db: AsyncDatabase, name: str, admin_netid: str) -> ObjectId:
    """Insert an organization together with its first admin; one document write, so it never exists adminless.

    A guest-only admin must not already belong to another active organization.
    """

    async def transaction(session: AsyncClientSession) -> ObjectId:
        await _lock_user(db, admin_netid, "system", session)
        if await db.users.find_one({"netid": admin_netid, "roles.role": GUEST_ONLY}, session=session):
            await _require_guest_capacity(db, admin_netid, session)
        now = datetime.now(timezone.utc)
        try:
            result = await db.organizations.insert_one(
                {
                    "name": name,
                    "timeCreated": now,
                    "members": [{"netid": admin_netid, "role": "admin", "timeCreated": now}],
                    "guests": [],
                    "domains": [],
                    "deleted": False,
                },
                session=session,
            )
        except pymongo.errors.DuplicateKeyError as error:
            raise OrganizationCreationFailed from error
        return cast(ObjectId, result.inserted_id)

    async with db.client.start_session() as session:
        return cast(ObjectId, await session.with_transaction(transaction, read_preference=ReadPreference.PRIMARY))


async def grant_guest_role(db: AsyncDatabase, netid: str, role: dict) -> None:
    """Site-admin guest grant: a guest-only user may keep at most one active organization."""

    async def transaction(session: AsyncClientSession) -> bool:
        await _require_guest_capacity(db, netid, session, grantor=role["granted_by"], allowed=1)
        await db.users.update_one(
            {"netid": netid, "roles.role": {"$ne": "guest"}}, {"$push": {"roles": role}}, session=session
        )
        return True

    await _run_membership_transaction(db, transaction)
