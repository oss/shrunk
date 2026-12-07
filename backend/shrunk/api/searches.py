"""Native browser search routes."""

from datetime import datetime
from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Request
from starlette.exceptions import HTTPException
from starlette.responses import Response
from shrunk.api.dependencies import current_user, schema_json
from shrunk.client.orgs import org_summary_pipeline
from shrunk.client.search_async import search_links
from shrunk.client.search_async import search_organizations
from shrunk.http import ContractRoute, LegacyJSONResponse, openapi_core_body
from shrunk.models.search import LinkSearch, SearchResults, SEARCH_SCHEMA
from shrunk.models.search import OrganizationSearch, SEARCH_ORG_SCHEMA

router = APIRouter(prefix="/api/core/search", route_class=ContractRoute)


@router.post(
    "", name="search.post_search_urls", response_model=SearchResults, openapi_extra=openapi_core_body(SEARCH_SCHEMA)
)
async def post_search_urls(request: Request) -> Response:
    req = (await schema_json(request, LinkSearch, SEARCH_SCHEMA)).root
    netid = await current_user(request)
    db = request.app.state.db
    admin = "admin" in request.state.roles
    sets = [item["set"] for item in req["set"]]
    if "all" in sets and not admin:
        raise HTTPException(403)
    if "guest" in request.state.roles:
        cursor = await db.organizations.aggregate([*org_summary_pipeline(netid, True), {"$limit": 1}], maxTimeMS=2000)
        async with cursor:
            orgs = await cursor.to_list(length=1)
        if not orgs:
            raise HTTPException(403)
        req["set"] = [{"set": "org", "org": str(orgs[0]["id"])}]
        sets = ["org"]
    if req.get("show_deleted_links", False) and not admin:
        raise HTTPException(403)
    if "org" in sets:
        for item in req["set"]:
            if item["set"] == "org":
                try:
                    item["org"] = ObjectId(item["org"])
                except InvalidId as error:
                    raise HTTPException(400) from error
                if not admin and not await db.organizations.find_one(
                    {"_id": item["org"], "members": {"$elemMatch": {"netid": netid}}}
                ):
                    raise HTTPException(403)
    for field in ("begin_time", "end_time"):
        if field in req:
            req[field] = datetime.fromisoformat(req[field])
    return LegacyJSONResponse(SearchResults(**await search_links(db, netid, req, admin)))


@router.post(
    "/org",
    name="search.post_search_orgs",
    response_model=SearchResults,
    openapi_extra=openapi_core_body(SEARCH_ORG_SCHEMA),
)
async def post_search_orgs(request: Request) -> Response:
    req = (await schema_json(request, OrganizationSearch, SEARCH_ORG_SCHEMA)).root
    netid = await current_user(request)
    if "admin" not in request.state.roles and (req.get("filter_deleted", False) or req.get("show_all", False)):
        raise HTTPException(403)
    return LegacyJSONResponse(SearchResults(**await search_organizations(request.app.state.db, netid, req)))
