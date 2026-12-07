"""Native async search with shared permission-scoped pipelines."""

from typing import Any
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.collation import Collation
from pymongo.errors import ExecutionTimeout
from werkzeug.exceptions import ServiceUnavailable
from shrunk.client.search import url_search_pipeline, prepare_search_result, validate_search_fields
from shrunk.client.links_async import may_edit, may_transfer, is_owner
from shrunk.client.orgs_async import get_organization
from shrunk.client.orgs import org_search_pipeline, prepare_org_search_result


SEARCH_DEADLINE_MS = 1000


async def search_links(
    db: AsyncDatabase[dict[str, Any]], netid: str, query: dict[str, Any], admin: bool
) -> dict[str, Any]:
    validate_search_fields(query, ("title", "alias", "url", "query", "owner"))
    try:
        return await _search_links(db, netid, query, admin)
    except ExecutionTimeout as error:
        raise ServiceUnavailable("Search timed out. Please try again.") from error


async def _search_links(
    db: AsyncDatabase[dict[str, Any]], netid: str, query: dict[str, Any], admin: bool
) -> dict[str, Any]:
    orgs = (
        await db.organizations.find(
            {"members.netid": netid, "deleted": False}, {"_id": 1}, max_time_ms=SEARCH_DEADLINE_MS
        ).to_list()
        if any(item["set"] == "shared" for item in query["set"])
        else []
    )
    rows = await (
        await db.urls.aggregate(
            url_search_pipeline(netid, query, [org["_id"] for org in orgs]),
            collation=Collation("en"),
            maxTimeMS=SEARCH_DEADLINE_MS,
        )
    ).to_list()
    result = rows[0]
    prepared = []
    for row in result["result"]:
        if row["owner"]["type"] == "org":
            org = await get_organization(db, row["owner"]["_id"])
            if org is not None:
                row["owner"]["org_name"] = org["name"]
        editable = await may_edit(db, row["_id"], netid, admin)
        deletable = not row.get("deleted", False) and (admin or await is_owner(db, row["_id"], netid))
        transferable = await may_transfer(db, row["_id"], netid, admin)
        prepared.append(prepare_search_result(row, editable, deletable, transferable))
    return {"count": result["count"][0]["count"] if result["count"] else 0, "results": prepared}


async def search_organizations(db: AsyncDatabase[dict[str, Any]], netid: str, query: dict[str, Any]) -> dict[str, Any]:
    validate_search_fields(query, ("query",))
    try:
        rows = await (
            await db.organizations.aggregate(
                org_search_pipeline(netid, query), collation=Collation("en"), maxTimeMS=SEARCH_DEADLINE_MS
            )
        ).to_list()
    except ExecutionTimeout as error:
        raise ServiceUnavailable("Organization search timed out. Please try again.") from error
    return prepare_org_search_result(rows[0] if rows else None)
