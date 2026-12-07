"""Native organization routes, migrated and verified one operation at a time."""

from shrunk.client.link_policy import may_bulk_own, may_bulk_transfer
from datetime import datetime, timezone
from collections.abc import AsyncIterator
import json
import jsonschema
import re
from shrunk.api.dependencies import has_json_content_type
from pymongo.collation import Collation
from pymongo.errors import DuplicateKeyError
from shrunk.api_errors import ApiProblem
from shrunk.client.exceptions import (
    GuestMembershipConflict,
    LastOrganizationAdmin,
    NoSuchObjectException,
    OrganizationCreationFailed,
)
from starlette.exceptions import HTTPException
from fastapi import APIRouter, Request, Depends
from bson import ObjectId
from shrunk.mongo_schema import MongoRef
from shrunk.client.orgs_async import (
    delete_organization,
    get_organization,
    create_member,
    create_organization,
    _change_member,
    add_guest,
)
from starlette.responses import Response
from shrunk.http import ClosingAsyncStreamingResponse
from shrunk.api.dependencies import current_user, require_admin, schema_json, valid_netid, university_guest
from shrunk.client.orgs import (
    org_summary_pipeline,
    org_links_pipeline,
    org_stats_pipeline,
    org_visit_pipeline,
    org_geoip_pipeline,
)
from shrunk.client.access_token import ACCESS_TOKEN_PERMISSIONS, token_summary
from shrunk.client.access_tokens_async import create_token, delete_token
from shrunk.http import ContractRoute, LegacyJSONResponse, json_default, openapi_core_body
from shrunk.models.user import UserDelete
from shrunk.models.org import (
    TokenCreate,
    TokenCreated,
    TokenSummary,
    ACCESS_TOKEN_ORG_SCHEMA,
    OrganizationTokens,
    DomainDetails,
    OrganizationGeoIp,
    OrganizationVisits,
    OrganizationStats,
    OrganizationLinks,
    OrganizationLinkSearch,
    OrganizationLinkSearchResults,
    StoredOrganization,
    MemberChange,
    MODIFY_ORG_MEMBER_SCHEMA,
    OrganizationPermissions,
    OrganizationValidity,
    VALIDATE_NAME_SCHEMA,
    VALIDATE_NETID_SCHEMA,
    AssociatedUrls,
    ListOrganizations,
    OrganizationList,
    OrgSummary,
    LIST_ORGS_SCHEMA,
    CreateOrganization,
    OrganizationCreated,
    CREATE_ORG_SCHEMA,
)

router = APIRouter(prefix="/api/core/org", route_class=ContractRoute)


@router.post(
    "/list", name="org.get_orgs", response_model=OrganizationList, openapi_extra=openapi_core_body(LIST_ORGS_SCHEMA)
)
async def get_orgs(request: Request) -> Response:
    data = await schema_json(request, ListOrganizations, LIST_ORGS_SCHEMA)
    netid = await current_user(request)
    if data.which == "all":
        require_admin(request)

    async def generate() -> AsyncIterator[str]:
        cursor = await request.app.state.db.organizations.aggregate(
            org_summary_pipeline(netid, data.which == "user"), batchSize=100, maxTimeMS=30000
        )
        async with cursor:
            yield '{"orgs":['
            first = True
            async for org in cursor:
                if not first:
                    yield ","
                first = False
                row = OrgSummary.model_validate(org).model_dump(exclude_unset=True, by_alias=True)
                yield json.dumps(row, default=json_default, sort_keys=True, separators=(",", ":"))
            yield "]}\n"

    return ClosingAsyncStreamingResponse(generate(), media_type="application/json")


_PROBLEM = {"application/json": {"schema": {"type": "object", "required": ["error"]}}}


@router.post(
    "",
    name="org.post_org",
    response_model=OrganizationCreated,
    responses={409: {"description": "Name already taken, or the admin is a guest elsewhere", "content": _PROBLEM}},
    openapi_extra=openapi_core_body(CREATE_ORG_SCHEMA),
)
async def post_org(request: Request) -> Response:
    data = await schema_json(request, CreateOrganization, CREATE_ORG_SCHEMA)
    netid = await current_user(request)
    if not {"admin", "facstaff"}.intersection(request.state.roles):
        raise HTTPException(403)
    try:
        identifier = await create_organization(request.app.state.db, data.name, netid)
    except GuestMembershipConflict as error:
        raise ApiProblem(
            409, "GUEST_MEMBERSHIP_CONFLICT", "Guest users can belong to only one organization."
        ) from error
    except OrganizationCreationFailed as error:
        raise ApiProblem(
            409,
            "ORGANIZATION_NAME_TAKEN",
            "An organization with this name already exists. Choose a different name.",
            fields={"name": "Choose a different organization name."},
        ) from error
    return LegacyJSONResponse(OrganizationCreated(id=str(identifier), name=data.name))


async def require_org_manager(request: Request, org_id: ObjectId, netid: str) -> None:
    if "admin" not in request.state.roles and not await request.app.state.db.organizations.find_one(
        {"_id": org_id, "members": {"$elemMatch": {"netid": netid, "role": "admin"}}}
    ):
        raise HTTPException(403)


@router.delete("/{org_id:ObjectId}", name="org.delete_org", status_code=204)
async def delete_org(request: Request, org_id: str, netid: str = Depends(current_user)) -> Response:
    identifier = ObjectId(org_id)
    await require_org_manager(request, identifier, netid)
    await delete_organization(request.app.state.db, identifier, netid)
    return Response("", status_code=204, media_type="text/html")


async def require_org_member(request: Request, org: dict | None, netid: str) -> None:
    if "admin" not in request.state.roles and not any(
        member["netid"] == netid for member in (org or {}).get("members", [])
    ):
        raise HTTPException(403)


@router.get("/{org_id:ObjectId}", name="org.get_org", response_model=OrgSummary)
async def get_org(request: Request, org_id: str, netid: str = Depends(current_user)) -> Response:
    org = await get_organization(request.app.state.db, ObjectId(org_id))
    await require_org_member(request, org, netid)
    if org is None:
        raise HTTPException(404)
    org["role"] = next((member["role"] for member in org["members"] if member["netid"] == netid), "member")
    # Historical non-admin/non-guest membership roles are exposed as member.
    if org["role"] not in {"admin", "guest"}:
        org["role"] = "member"
    org["id"] = org.pop("_id")
    return LegacyJSONResponse(OrgSummary(**org).model_dump(exclude_unset=True, by_alias=True))


@router.get("/{org_id:ObjectId}/hasAssociatedUrls", name="org.check_urls", response_model=AssociatedUrls)
async def check_urls(request: Request, org_id: str, netid: str = Depends(current_user)) -> Response:
    identifier = ObjectId(org_id)
    await require_org_manager(request, identifier, netid)
    count = await request.app.state.db.urls.count_documents(
        {"$or": [{"viewers._id": identifier}, {"editors._id": identifier}, {"owner._id": identifier}]}
    )
    return LegacyJSONResponse(AssociatedUrls(hasAssociatedUrls=count > 0))


@router.post(
    "/validate_name",
    name="org.validate_org_name",
    response_model=OrganizationValidity,
    openapi_extra=openapi_core_body(VALIDATE_NAME_SCHEMA),
)
async def validate_org_name(request: Request) -> Response:
    data = await schema_json(request, CreateOrganization, VALIDATE_NAME_SCHEMA)
    await current_user(request)
    valid = not await request.app.state.db.organizations.find_one({"name": data.name})
    result = (
        OrganizationValidity(valid=valid)
        if valid
        else OrganizationValidity(valid=False, reason="That name is already taken.")
    )
    return LegacyJSONResponse(result.model_dump(exclude_unset=True))


@router.post(
    "/validate_netid",
    name="org.validate_netid",
    response_model=OrganizationValidity,
    openapi_extra=openapi_core_body(VALIDATE_NETID_SCHEMA),
)
async def validate_netid(request: Request) -> Response:
    data = await schema_json(request, UserDelete, VALIDATE_NETID_SCHEMA)
    await current_user(request)
    valid = await valid_netid(request, data.netid)
    result = (
        OrganizationValidity(valid=valid)
        if valid
        else OrganizationValidity(valid=False, reason="That NetID is not valid.")
    )
    return LegacyJSONResponse(result.model_dump(exclude_unset=True))


@router.post(
    "/validate_guest",
    name="org.validate_guest",
    response_model=OrganizationValidity,
    openapi_extra=openapi_core_body(VALIDATE_NETID_SCHEMA),
)
async def validate_guest(request: Request) -> Response:
    data = await schema_json(request, UserDelete, VALIDATE_NETID_SCHEMA)
    await current_user(request)
    valid = await university_guest(request, data.netid)
    result = (
        OrganizationValidity(valid=valid)
        if valid
        else OrganizationValidity(valid=False, reason="That NetID does not have the guest role.")
    )
    return LegacyJSONResponse(result.model_dump(exclude_unset=True))


@router.get("/valid-permissions", name="org.getValidPermissions", response_model=OrganizationPermissions)
async def get_valid_permissions(request: Request, netid: str = Depends(current_user)) -> Response:
    return LegacyJSONResponse(OrganizationPermissions(permissions=ACCESS_TOKEN_PERMISSIONS))


@router.put("/{org_id:ObjectId}/member/{member_netid}", name="org.put_org_member", status_code=204)
async def put_org_member(
    request: Request, org_id: str, member_netid: str, netid: str = Depends(current_user)
) -> Response:
    identifier = ObjectId(org_id)
    await require_org_manager(request, identifier, netid)
    try:
        await create_member(request.app.state.db, identifier, member_netid)
    except GuestMembershipConflict:
        return Response("Guest user already belongs to an organization", status_code=400, media_type="text/html")
    return Response("", status_code=204, media_type="text/html")


@router.delete(
    "/{org_id:ObjectId}/member/{member_netid}",
    name="org.delete_org_member",
    status_code=204,
)
async def delete_org_member(
    request: Request, org_id: str, member_netid: str, netid: str = Depends(current_user)
) -> Response:
    identifier = ObjectId(org_id)
    if netid != member_netid:
        await require_org_manager(request, identifier, netid)
    try:
        await _change_member(request.app.state.db, identifier, member_netid, None)
    except LastOrganizationAdmin as error:
        raise HTTPException(400) from error
    return Response("", status_code=204, media_type="text/html")


@router.patch(
    "/{org_id:ObjectId}/member/{member_netid}",
    name="org.patch_org_member",
    status_code=204,
    openapi_extra=openapi_core_body(MODIFY_ORG_MEMBER_SCHEMA),
)
async def patch_org_member(request: Request, org_id: str, member_netid: str) -> Response:
    data = await schema_json(request, MemberChange, MODIFY_ORG_MEMBER_SCHEMA)
    netid = await current_user(request)
    identifier = ObjectId(org_id)
    await require_org_manager(request, identifier, netid)
    if data.role is not None:
        if data.role == "guest" and not await university_guest(request, member_netid):
            return Response("That NetID does not have the guest role.", status_code=400, media_type="text/html")
        try:
            if data.role == "guest":
                await add_guest(request.app.state.db, identifier, member_netid, netid, change_existing=True)
            else:
                await _change_member(request.app.state.db, identifier, member_netid, data.role)
        except LastOrganizationAdmin as error:
            raise HTTPException(400) from error
        except GuestMembershipConflict:
            return Response("Guest user already belongs to an organization", status_code=400, media_type="text/html")
    return Response("", status_code=204, media_type="text/html")


@router.put("/{org_id:ObjectId}/guest/{member_netid}", name="org.put_org_guest", status_code=204)
async def put_org_guest(
    request: Request, org_id: str, member_netid: str, netid: str = Depends(current_user)
) -> Response:
    identifier = ObjectId(org_id)
    await require_org_manager(request, identifier, netid)
    if not await university_guest(request, member_netid):
        return Response("That NetID does not have the guest role.", status_code=400, media_type="text/html")
    try:
        await add_guest(request.app.state.db, identifier, member_netid, netid)
    except GuestMembershipConflict:
        return Response("Guest user already belongs to an organization", status_code=400, media_type="text/html")
    return Response("", status_code=204, media_type="text/html")


@router.put(
    "/{org_id:ObjectId}/rename/{new_org_name}",
    name="org.rename_org",
    response_model=StoredOrganization,
    responses={
        400: {"description": "Invalid organization name", "content": _PROBLEM},
        404: {"description": "Organization not found", "content": _PROBLEM},
        409: {"description": "Organization name already taken", "content": _PROBLEM},
    },
)
async def put_org_name(
    request: Request, org_id: str, new_org_name: str, netid: str = Depends(current_user)
) -> Response:
    identifier = ObjectId(org_id)
    db = request.app.state.db
    org = await get_organization(db, identifier)
    if org is None:
        raise HTTPException(404)
    await require_org_manager(request, identifier, netid)
    try:
        jsonschema.validate({"name": new_org_name}, CREATE_ORG_SCHEMA)
    except jsonschema.ValidationError as error:
        raise ApiProblem(
            400, "INVALID_REQUEST", "Invalid organization name.", fields={"name": error.message}
        ) from error
    if await db.organizations.find_one({"name": new_org_name}):
        raise HTTPException(403)
    try:
        await db.organizations.update_one({"_id": identifier}, {"$set": {"name": new_org_name}})
    except DuplicateKeyError as error:
        raise ApiProblem(409, "ORGANIZATION_NAME_TAKEN", "An organization with this name already exists.") from error
    org = await get_organization(db, identifier)
    return LegacyJSONResponse(
        StoredOrganization.model_validate(org).model_dump(exclude_unset=True, by_alias=True)
        if org is not None
        else None
    )


async def capability_org_ids(request: Request, netid: str) -> tuple[set[ObjectId], set[ObjectId]]:
    member_ids, admin_ids = set(), set()
    async for org in request.app.state.db.organizations.find({"members.netid": netid}, {"deleted": 1, "members.$": 1}):
        if org["members"][0].get("role") == "admin":
            admin_ids.add(org["_id"])
        if not org.get("deleted", False):
            member_ids.add(org["_id"])
    return member_ids, admin_ids


def set_link_capabilities(
    request: Request, link: dict, netid: str, member_ids: set[ObjectId], admin_ids: set[ObjectId]
) -> None:
    is_admin = "admin" in request.state.roles
    deleted = link.get("deleted", False)
    link["canDelete"] = not deleted and (is_admin or may_bulk_own(link, netid, admin_ids))
    link["canTransfer"] = not deleted and (is_admin or may_bulk_transfer(link, netid, member_ids))


@router.get("/{org_id:ObjectId}/links", name="org.get_org_links", response_model=OrganizationLinks)
async def get_org_links(request: Request, org_id: str, netid: str = Depends(current_user)) -> Response:
    identifier = ObjectId(org_id)
    db = request.app.state.db
    org = await get_organization(db, identifier)
    if org is None:
        raise HTTPException(404)
    await require_org_member(request, org, netid)
    if request.method == "HEAD":
        return Response(content=b"", media_type="application/json")

    async def generate() -> AsyncIterator[str]:
        cursor = await db.urls.aggregate(org_links_pipeline(identifier), batchSize=250, maxTimeMS=30000)
        async with cursor:
            yield "["
            first = True
            org_ids = await capability_org_ids(request, netid)
            async for link in cursor:
                set_link_capabilities(request, link, netid, *org_ids)
                if not first:
                    yield ","
                first = False
                yield json.dumps(link, default=json_default, sort_keys=True, separators=(",", ":"))
            yield "]\n"

    return ClosingAsyncStreamingResponse(generate(), media_type="application/json")


ORG_LINK_SEARCH_SCHEMA = OrganizationLinkSearch.model_json_schema()


@router.post(
    "/{org_id:ObjectId}/links/search",
    name="org.search_org_links",
    response_model=OrganizationLinkSearchResults,
    openapi_extra=openapi_core_body(ORG_LINK_SEARCH_SCHEMA, unsupported_media=True),
)
async def search_org_links(request: Request, org_id: str) -> Response:
    if not has_json_content_type(request):
        raise HTTPException(415)
    query = await schema_json(request, OrganizationLinkSearch, ORG_LINK_SEARCH_SCHEMA)
    netid = await current_user(request)
    identifier = ObjectId(org_id)
    db = request.app.state.db
    org = await get_organization(db, identifier)
    if org is None:
        raise HTTPException(404)
    await require_org_member(request, org, netid)

    pipeline = org_links_pipeline(identifier)
    if query.show_deleted:
        await require_org_manager(request, identifier, netid)
        pipeline[0]["$match"].pop("deleted")
    now = datetime.now(timezone.utc)
    pipeline.append(
        {
            "$addFields": {
                "is_expired": {
                    "$and": [
                        {"$ne": [{"$ifNull": ["$expiration_time", None]}, None]},
                        {"$lte": ["$expiration_time", now]},
                    ]
                }
            }
        }
    )
    filters: dict = {"role": {"$in": query.roles}}
    for field, value in (
        ("title", query.title),
        ("alias", query.alias),
        ("long_url", query.url),
        ("owner.org_name", query.owner),
    ):
        if value.strip():
            filters[field] = {"$regex": re.escape(value.strip()), "$options": "i"}
    if not query.show_expired:
        filters["is_expired"] = False
    filters["is_tracking_pixel_link"] = True if query.show_type == "tracking_pixels" else {"$ne": True}
    if query.begin_time or query.end_time:
        filters["timeCreated"] = {}
        if query.begin_time:
            filters["timeCreated"]["$gte"] = query.begin_time
        if query.end_time:
            filters["timeCreated"]["$lte"] = query.end_time
    pipeline.append({"$match": filters})
    key = {"relevance": "_id", "created_time": "timeCreated", "title": "title", "visits": "visits"}[query.sort_key]
    direction = 1 if query.sort_key == "relevance" or query.sort_order == "ascending" else -1
    sort = {key: direction, "_id": direction}
    pipeline.append(
        {
            "$facet": {
                "count": [{"$count": "count"}],
                "results": [{"$sort": sort}, {"$skip": query.skip}, {"$limit": query.limit}],
            }
        }
    )
    rows = await (await db.urls.aggregate(pipeline, collation=Collation("en"), maxTimeMS=5000)).to_list(length=1)
    result = rows[0]
    org_ids = await capability_org_ids(request, netid)
    for link in result["results"]:
        set_link_capabilities(request, link, netid, *org_ids)
    return LegacyJSONResponse(
        {"count": result["count"][0]["count"] if result["count"] else 0, "results": result["results"]}
    )


@router.get("/{org_id:ObjectId}/stats", name="org.get_org_stats", response_model=OrganizationStats)
async def get_org_stats(request: Request, org_id: str, netid: str = Depends(current_user)) -> Response:
    identifier = ObjectId(org_id)
    db = request.app.state.db
    org = await get_organization(db, identifier)
    if org is None:
        raise HTTPException(404)
    await require_org_member(request, org, netid)
    rows = await (await db.urls.aggregate(org_stats_pipeline(identifier), maxTimeMS=30000)).to_list(length=None)
    result = rows[0] if rows else {"total_links": 0, "total_visits": 0, "unique_visits": 0}
    return LegacyJSONResponse(OrganizationStats(**result))


@router.get("/{org_id:ObjectId}/stats/visits", name="org.get_org_visit_stats", response_model=OrganizationVisits)
async def get_org_visit_stats(request: Request, org_id: str, netid: str = Depends(current_user)) -> Response:
    identifier = ObjectId(org_id)
    await require_org_manager(request, identifier, netid)
    rows = await (
        await request.app.state.db.organizations.aggregate(org_visit_pipeline(identifier), maxTimeMS=30000)
    ).to_list(length=None)
    return LegacyJSONResponse(OrganizationVisits(visits=rows))


@router.get("/{org_id:ObjectId}/stats/geoip", name="org.get_org_geoip_stats", response_model=OrganizationGeoIp)
async def get_org_geoip_stats(request: Request, org_id: str, netid: str = Depends(current_user)) -> Response:
    identifier = ObjectId(org_id)
    await require_org_manager(request, identifier, netid)
    rows = await (
        await request.app.state.db.organizations.aggregate(org_geoip_pipeline(identifier), maxTimeMS=30000)
    ).to_list(length=None)
    return LegacyJSONResponse(OrganizationGeoIp(geoip=rows[0] if rows else {"us": [], "world": []}))


async def domain_details(request: Request) -> DomainDetails:
    try:
        data = DomainDetails.model_validate(
            json.loads(await request.body()) if has_json_content_type(request) else None
        )
    except ValueError as error:
        raise ApiProblem(400, "INVALID_JSON", "The request body must contain valid JSON.") from error
    if not data.org_name or not data.domain_name:
        raise ApiProblem(400, "MISSING_DOMAIN_DETAILS", "Provide both an organization name and a domain name.")
    require_admin(request)
    return data


@router.put(
    "/domain",
    name="org.put_domain",
    status_code=204,
    openapi_extra=openapi_core_body(DomainDetails.model_json_schema()),
)
async def put_domain(request: Request, netid: str = Depends(current_user)) -> Response:
    data = await domain_details(request)
    db = request.app.state.db
    existing = await db.organizations.find_one({"domains.domain": data.domain_name})
    success = False
    if not (data.domain_name in {"go", "shrunk"} or data.domain_name.startswith("localhost") or existing):
        org = await db.organizations.find_one({"name": data.org_name})
        if org is not None:
            result = await db.organizations.update_one(
                org, {"$addToSet": {"domains": {"domain": data.domain_name, "timeCreated": datetime.now(timezone.utc)}}}
            )
            success = result.modified_count == 1
    if not success:
        raise ApiProblem(500, "DOMAIN_CREATION_FAILED", "The domain could not be created. Please try again.")
    return Response("", status_code=204, media_type="text/html")


@router.delete(
    "/domain",
    name="org.delete_domain",
    status_code=204,
    openapi_extra=openapi_core_body(DomainDetails.model_json_schema()),
)
async def delete_domain(request: Request, netid: str = Depends(current_user)) -> Response:
    data = await domain_details(request)
    db = request.app.state.db
    org = await db.organizations.find_one({"name": data.org_name})
    success = False
    if org is not None:
        result = await db.organizations.update_one(
            {"name": data.org_name}, {"$pull": {"domains": {"domain": data.domain_name}}}
        )
        success = result.modified_count == 1
    if not success:
        raise ApiProblem(500, "DOMAIN_DELETION_FAILED", "The domain could not be deleted. Please try again.")
    return Response("", status_code=204, media_type="text/html")


def stream_token_summaries(request: Request, query: dict) -> Response:
    if request.method == "HEAD":
        return Response(content=b"", media_type="application/json")

    async def generate() -> AsyncIterator[str]:
        cursor = request.app.state.db.access_tokens.find(query).batch_size(100).max_time_ms(30000)
        async with cursor:
            yield '{"tokens":['
            first = True
            async for token in cursor:
                if not first:
                    yield ","
                first = False
                row = TokenSummary.model_validate(token_summary(token)).model_dump()
                yield json.dumps(row, default=json_default, sort_keys=True, separators=(",", ":"))
            yield "]}\n"

    return ClosingAsyncStreamingResponse(generate(), media_type="application/json")


@router.get("/{org_id:ObjectId}/access_token", name="org.get_access_tokens", response_model=OrganizationTokens)
async def get_access_tokens(request: Request, org_id: str, netid: str = Depends(current_user)) -> Response:
    identifier = ObjectId(org_id)
    await require_org_manager(request, identifier, netid)
    db = request.app.state.db
    if await get_organization(db, identifier) is None:
        return Response("No such org", status_code=400, media_type="text/html")
    return stream_token_summaries(request, {"owner._id": identifier})


@router.get("/super_token", name="org.get_super_tokens", response_model=OrganizationTokens)
async def get_super_tokens(request: Request, netid: str = Depends(current_user)) -> Response:
    require_admin(request)
    return stream_token_summaries(request, {"owner.type": "netid"})


@router.post(
    "/access_token",
    name="org.create_access_token",
    response_model=TokenCreated,
    status_code=201,
    openapi_extra=openapi_core_body(ACCESS_TOKEN_ORG_SCHEMA),
)
async def create_access_token(request: Request) -> Response:
    data = await schema_json(request, TokenCreate, ACCESS_TOKEN_ORG_SCHEMA)
    netid = await current_user(request)
    if not data.permissions:
        return Response("permissions is missing", status_code=400, media_type="text/html")
    owner: MongoRef = {"type": "netid", "_id": netid}
    if data.organizationId is not None:
        if not ObjectId.is_valid(data.organizationId):
            return Response("Invalid org id", status_code=400, media_type="text/html")
        identifier = ObjectId(data.organizationId)
        owner = {"type": "org", "_id": identifier}
        if await get_organization(request.app.state.db, identifier) is None:
            return Response("No such org", status_code=400, media_type="text/html")
        await require_org_manager(request, identifier, netid)
    else:
        require_admin(request)
    if any(permission not in ACCESS_TOKEN_PERMISSIONS for permission in data.permissions):
        return Response("invalid permissions", status_code=400, media_type="text/html")
    token = await create_token(
        request.app.state.db,
        owner,
        data.title,
        data.description,
        netid,
        data.permissions,
        request.app.state.settings.access_token_lifetime_days,
    )
    return LegacyJSONResponse(TokenCreated(access_token=token), status_code=201)


@router.delete("/access_token/{token_id:ObjectId}", name="org.delete_access_token", status_code=204)
async def delete_access_token(request: Request, token_id: str, netid: str = Depends(current_user)) -> Response:
    identifier = ObjectId(token_id)
    db = request.app.state.db
    token = await db.access_tokens.find_one({"_id": identifier})
    if token is None:
        raise HTTPException(404)
    owner = token["owner"]
    if owner["type"] == "org":
        await require_org_manager(request, ObjectId(owner["_id"]), netid)
    else:
        require_admin(request)
    try:
        await delete_token(db, identifier, netid)
    except NoSuchObjectException as error:
        raise HTTPException(404) from error
    return Response("", status_code=204, media_type="text/html")
