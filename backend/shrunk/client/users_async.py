"""Native async user operations needed by the migrated identity routes."""

from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError
from shrunk.client.users import user_document
from shrunk.settings import Settings
from shrunk.util.ldap import _query_netid
from starlette.concurrency import run_in_threadpool
import logging


async def initialize_user(db: AsyncDatabase, netid: str, role: str | list[str], grantor: str = "system") -> None:
    document = user_document(netid, role, grantor)
    if await db.users.find_one({"netid": netid}):
        return
    try:
        await db.users.insert_one(document)
    except DuplicateKeyError:
        pass  # A concurrent request already initialized the user.


async def reconcile_sso_roles(db: AsyncDatabase, netid: str, roles: list[str]) -> None:
    await initialize_user(db, netid, roles)
    for role in user_document(netid, roles)["roles"]:
        await db.users.update_one({"netid": netid, "roles.role": {"$ne": role["role"]}}, {"$push": {"roles": role}})


async def valid_netid(db: AsyncDatabase, netid: str, settings: Settings, logger: logging.Logger) -> bool:
    if settings.dev_logins and netid.upper().startswith("DEV_"):
        return True
    if await db.users.find_one({"netid": netid}):
        return True
    result = await run_in_threadpool(_query_netid, netid, settings=settings, logger=logger)
    return bool(result)


async def get_public_users(db: AsyncDatabase, operations: list[dict]) -> list[dict]:
    from shrunk.client.users import user_list_pipeline

    rows = await (await db.users.aggregate(user_list_pipeline(operations))).to_list()
    return [{key: row[key] for key in ("netid", "roles", "linksCreated", "organizations")} for row in rows]
