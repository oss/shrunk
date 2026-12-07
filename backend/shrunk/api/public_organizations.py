"""Native public organization operations preserving the v1 contract."""

import json
from contextlib import aclosing
from collections.abc import AsyncIterator
from fastapi import APIRouter, Request
from bson import ObjectId
from starlette.responses import Response
from shrunk.http import ClosingAsyncStreamingResponse
from shrunk.api.dependencies import current_token, schema_json
from shrunk.api_errors import ApiProblem
from shrunk.client.orgs import org_summary_pipeline
from shrunk.client.users_async import valid_netid
from shrunk.client.links_async import iter_public_org_links, public_org_links_query, get_public_link
from shrunk.client.exceptions import GuestMembershipConflict, NoSuchObjectException, OrganizationCreationFailed
from shrunk.client.orgs_async import create_organization as insert_organization
from shrunk.models.public_org import PublicCreateOrganization, PublicOrganizationCreated, CREATE_ORGANIZATION_SCHEMA
from shrunk.models.public_link import PublicLinks, PublicLink
from shrunk.http import ContractRoute, LegacyJSONResponse, json_default, openapi_json_body
from shrunk.models.public_org import (
    PublicOrganization,
    PublicOrganizations,
    PublicUserOrganization,
    PublicUserOrganizations,
)

router = APIRouter(prefix="/api/v1/organizations", route_class=ContractRoute)


async def stream_organizations(request: Request, netid: str | None = None) -> Response:
    if request.method == "HEAD":
        return Response(content=b"", media_type="application/json")

    async def generate() -> AsyncIterator[str]:
        cursor = await request.app.state.db.organizations.aggregate(
            org_summary_pipeline(netid or "", netid is not None), batchSize=100, maxTimeMS=30000
        )
        try:
            yield '{"organizations":['
            first = True
            async for org in cursor:
                if not first:
                    yield ","
                first = False
                data = (
                    PublicUserOrganization(orgId=org["id"], name=org["name"], role=org["role"])
                    if netid is not None
                    else PublicOrganization(
                        orgId=org["id"], name=org["name"], members=[member["netid"] for member in org["members"]]
                    )
                )
                yield json.dumps(data.model_dump(), default=json_default, sort_keys=True, separators=(",", ":"))
            yield "]}\n"
        finally:
            await cursor.close()

    return ClosingAsyncStreamingResponse(generate(), media_type="application/json")


async def stream_public_org_links(request: Request, identifier: ObjectId, *, pixels: bool = False) -> Response:
    db = request.app.state.db
    query = {**public_org_links_query(identifier, pixels), "owner.type": "org"}
    if await db.urls.find_one(query, {"_id": 1}) and not await db.organizations.find_one({"_id": identifier}):
        raise ApiProblem(
            404,
            "NO_SUCH_OBJECT",
            "No tracking pixel links found for organization" if pixels else "No links found for organization",
            details="The organization does not contain any tracking pixel links or the id is invalid."
            if pixels
            else "The organization does not contain any links or the id is invalid.",
        )

    async def generate() -> AsyncIterator[str]:
        yield '{"links":['
        first = True
        async with aclosing(iter_public_org_links(db, identifier, pixels)) as links:
            async for link in links:
                if not first:
                    yield ","
                first = False
                data = PublicLink.model_validate(link).model_dump(by_alias=True)
                yield json.dumps(data, default=json_default, sort_keys=True, separators=(",", ":"))
        yield "]}\n"

    return ClosingAsyncStreamingResponse(() if request.method == "HEAD" else generate(), media_type="application/json")


@router.get(
    "/{org_id:ObjectId}/links",
    name="orgv1.get_org_links",
    response_model=PublicLinks,
    responses={404: {"description": "Organization owner not found"}},
)
async def get_org_links(request: Request, org_id: str) -> Response:
    owner = await current_token(request, "read:links")
    identifier = ObjectId(org_id)
    if owner["type"] == "org" and owner["_id"] != identifier:
        raise ApiProblem(
            403,
            "ORG_TOKEN_MISMATCH",
            "Organization mismatch",
            details="The provided organization_id does not match the organization associated with your access token",
        )
    return await stream_public_org_links(request, identifier)


@router.get(
    "",
    name="orgv1.get_all_organizations",
    response_model=PublicOrganizations,
    openapi_extra={"x-legacy-methods": ["GET", "HEAD", "POST"]},
)
async def get_all_organizations(request: Request) -> Response:
    owner = await current_token(request, "read:organizations")
    if owner["type"] != "netid":
        raise ApiProblem(
            403,
            "INSUFFICIENT_PERMISSIONS",
            "You do not have permission to view all organizations",
            details="This operation requires a Super Token",
        )
    return await stream_organizations(request)


@router.get("/{netid}", name="orgv1.get_user_organizations", response_model=PublicUserOrganizations)
async def get_user_organizations(request: Request, netid: str) -> Response:
    owner = await current_token(request, "read:organizations")
    if owner["type"] != "netid":
        raise ApiProblem(
            403,
            "INSUFFICIENT_PERMISSIONS",
            "You do not have permission to view this users organizations",
            details="This operation requires a Super Token",
        )
    if not await valid_netid(request.app.state.db, netid, request.app.state.settings, request.app.state.logger):
        raise ApiProblem(400, "INVALID_NETID", "Invalid netid", details="The provided netid does not exist")
    return await stream_organizations(request, netid)


@router.get(
    "/{org_id:ObjectId}/links/{link_id:ObjectId}",
    name="orgv1.get_org_link",
    response_model=PublicLink,
    responses={404: {"description": "Link or owner not found"}},
)
async def get_org_link(request: Request, org_id: str, link_id: str) -> Response:
    owner = await current_token(request, "read:links")
    identifier = ObjectId(org_id)
    if owner["type"] == "org" and owner["_id"] != identifier:
        raise ApiProblem(
            403,
            "ORG_TOKEN_MISMATCH",
            "Organization mismatch",
            details="The provided organization_id does not match the organization associated with your access token",
        )
    try:
        link = await get_public_link(request.app.state.db, ObjectId(link_id), False)
    except NoSuchObjectException as error:
        raise ApiProblem(
            404, "NO_SUCH_OBJECT", "Link not found", details="This link does not exist or the id is invalid."
        ) from error
    if link["owner"]["_id"] != identifier:
        raise ApiProblem(
            403,
            "ORG_ISNT_OWNER",
            "Organization is not the owner",
            details="The specified organization does not own this link or the id is invalid.",
        )
    return LegacyJSONResponse(PublicLink.model_validate(link))


@router.post(
    "",
    name="orgv1.create_organization",
    response_model=PublicOrganizationCreated,
    status_code=201,
    responses={409: {"description": "Organization name is already in use, or the owner is a guest elsewhere"}},
    openapi_extra=openapi_json_body(CREATE_ORGANIZATION_SCHEMA),
)
async def create_organization(request: Request) -> Response:
    data = await schema_json(request, PublicCreateOrganization, CREATE_ORGANIZATION_SCHEMA)
    owner = await current_token(request, "create:organizations")
    if owner["type"] != "netid":
        raise ApiProblem(
            403,
            "INSUFFICIENT_PERMISSIONS",
            "You do not have permission to create organizations",
            details="This operation requires a Super Token",
        )
    db = request.app.state.db
    if not await valid_netid(db, data.owner_netid, request.app.state.settings, request.app.state.logger):
        raise ApiProblem(400, "INVALID_NETID", "Invalid netid", details="The provided netid does not exist")
    user = await db.users.find_one({"netid": data.owner_netid})
    if not {"admin", "facstaff"}.intersection(role.get("role") for role in (user or {}).get("roles", [])):
        raise ApiProblem(
            403, "INVALID_ROLE", "Invalid role", details="The provided netid does not have the required role"
        )
    try:
        identifier = await insert_organization(db, data.name, data.owner_netid)
    except GuestMembershipConflict as error:
        raise ApiProblem(
            409,
            "GUEST_MEMBERSHIP_CONFLICT",
            "Guest membership conflict",
            details="Guest users can belong to only one organization",
        ) from error
    except OrganizationCreationFailed as error:  # the unique name index rejected the insert
        raise ApiProblem(
            409, "INVALID_NAME", "Invalid organization name", details="The organization name is already in use"
        ) from error
    return LegacyJSONResponse(
        PublicOrganizationCreated.model_validate({"organization": {"_id": identifier, "name": data.name}}),
        status_code=201,
    )
