"""Native public link operations preserving both current and legacy paths."""

from shrunk.http import registered_route_paths

from fastapi import APIRouter, Request, HTTPException
from pydantic import ValidationError
from bson import ObjectId
from starlette.responses import Response, StreamingResponse
from shrunk.http import ClosingAsyncStreamingResponse
from starlette.concurrency import run_in_threadpool
from shrunk.util.qr import qr_png
from shrunk.api.dependencies import current_token, schema_json
from shrunk.api_errors import ApiProblem
from shrunk.client.exceptions import (
    NoSuchObjectException,
    NotUserOrOrg,
    BadLongURLException,
    BadAliasException,
    SecurityRiskDetected,
    LinkIsPendingOrRejected,
)
from shrunk.client.links_async import create_public_link
from shrunk.client.users_async import valid_netid
from shrunk.util.string import valid_destination
from bson.errors import InvalidId
from datetime import datetime
from typing import Any
from shrunk.util.stats import anonymized_visit
from shrunk.client.links_async import (
    get_public_link,
    get_link_info,
    patch_public_link,
    get_owner,
    visits_query,
    visitor_id_for,
)
from shrunk.api.public_organizations import get_org_link
from shrunk.http import ContractRoute, LegacyJSONResponse, json_default, openapi_json_body
from collections.abc import AsyncIterator
import json
from collections import OrderedDict
from shrunk.models.public_link import (
    PublicLink,
    PublicVisitQuery,
    PublicVisits,
    PublicLinkPatch,
    PublicLinkUpdated,
    UPDATE_LINK_SCHEMA,
    PublicLinkCounts,
    PublicCreateLink,
    PublicLinkCreated,
    CREATE_LINK_SCHEMA,
)
from shrunk.mongo_schema import MongoRef

router = APIRouter(prefix="/api/v1/links", route_class=ContractRoute)
router.add_api_route(
    "/{org_id:ObjectId}/{link_id:ObjectId}",
    get_org_link,
    methods=["GET"],
    name="linkv1.get_org_link",
    response_model=PublicLink,
    responses={404: {"description": "Link or owner not found"}},
)


async def _public_link_owner(request: Request, req: dict[str, Any], token_owner: MongoRef) -> dict[str, Any]:
    org_id = req.get("organization_id")
    requested_netid = req.get("owner_netid")
    if requested_netid is not None and org_id is not None:
        raise ApiProblem(
            400,
            "CONFLICTING_FIELDS",
            "Conflicting fields: owner_netid and organization_id",
            details="Provide either 'owner_netid' or 'organization_id', not both.",
        )
    if requested_netid is not None:
        if token_owner["type"] != "netid":
            raise ApiProblem(
                403,
                "INSUFFICIENT_PERMISSIONS",
                "You do not have permission to create netid-owned links",
                details="This operation requires a Super Token",
            )
        if not await valid_netid(
            request.app.state.db, requested_netid, request.app.state.settings, request.app.state.logger
        ):
            raise ApiProblem(
                400,
                "INVALID_OWNER_NETID",
                "The provided owner netid is not valid",
                details="The netid must be a valid netid string.",
            )
        return {"_id": requested_netid, "type": "netid"}

    if org_id is not None:
        try:
            org_id = ObjectId(org_id)
        except InvalidId as error:
            raise ApiProblem(
                400,
                "INVALID_ORG_ID_FORMAT",
                "Organization_id is not a valid ObjectId",
                details="The provided organization_id is not a valid ObjectId",
            ) from error
    if token_owner["type"] == "org":
        if org_id is None:
            org_id = token_owner["_id"]
        elif org_id != token_owner["_id"]:
            raise ApiProblem(
                403,
                "ORG_TOKEN_MISMATCH",
                "Organization mismatch",
                details="The provided organization_id does not match the organization associated with your access token",
            )
    elif org_id is None:
        raise ApiProblem(
            400,
            "MISSING_FIELD",
            "Missing required field: organization_id",
            details="Provide organization_id for organization-owned links, or provide owner for netid-owned links.",
        )
    return {"_id": org_id, "type": "org"}


async def _create_public_link_from_request(
    request: Request, req: dict[str, Any], owner: dict[str, Any], token_owner: MongoRef
) -> tuple[ObjectId, str, bool]:
    if "long_url" not in req:
        raise ApiProblem(
            400, "MISSING_FIELD", "Missing required field: long_url", details="Provide long_url for non-tracking links."
        )
    if not valid_destination(req["long_url"]):
        raise ApiProblem(400, "BAD_LONG_URL", "Invalid long_url", details="The provided URL is not valid.")
    expiration = datetime.fromisoformat(req["expiration_time"].replace("Z", "")) if "expiration_time" in req else None
    try:
        return await create_public_link(
            request.app.state.db,
            req.get("title") or "Untitled Link",
            req["long_url"],
            req.get("alias"),
            expiration,
            owner,
            request.client.host if request.client else "",
            request.app.state.settings,
            request.app.state.logger,
            route_paths=registered_route_paths(request.app),
            check_existing=req.get("check_existing", False),
            created_with_super_token=owner["type"] == "netid",
        )
    except BadLongURLException as error:
        raise ApiProblem(400, "BAD_LONG_URL", "Invalid long_url", details="The provided URL is not valid.") from error
    except SecurityRiskDetected, LinkIsPendingOrRejected:
        raise ApiProblem(
            403,
            "SECURITY_RISK_DETECTED",
            "Link is detected as a potential security risk. Please contact system administration.",
            details="The link provided has a security risk.",
        )
    except NotUserOrOrg as error:
        raise ApiProblem(
            400,
            "INVALID_ORG_ID",
            "Invalid organization_id",
            details="The provided organization_id does not correspond to a valid organization.",
        ) from error
    except BadAliasException as error:
        raise ApiProblem(
            400,
            "BAD_ALIAS",
            "Invalid or duplicate alias",
            details="Alias already exists or contains invalid characters.",
        ) from error
    except NoSuchObjectException as error:
        raise ApiProblem(
            400, "BAD_OBJECT_EXCEPTION", "Bad object id", details="A referenced object id was invalid or not found."
        ) from error


@router.get(
    "/{link_id:ObjectId}",
    name="linkv1.get_link",
    response_model=PublicLinkCounts,
    responses={404: {"description": "Link or owner not found"}},
    openapi_extra={"x-legacy-methods": ["GET", "HEAD", "PATCH"]},
)
async def get_link(request: Request, link_id: str) -> Response:
    owner = await current_token(request, "read:links")
    if owner["type"] != "netid":
        raise ApiProblem(
            403,
            "INSUFFICIENT_PERMISSIONS",
            "You do not have permission to view links",
            details="This operation requires a Super Token",
        )
    try:
        link = await get_public_link(request.app.state.db, ObjectId(link_id), False)
    except NoSuchObjectException as error:
        raise ApiProblem(
            404, "NO_SUCH_OBJECT", "Link not found", details="This link does not exist or the id is invalid."
        ) from error
    return LegacyJSONResponse(PublicLinkCounts.model_validate(link))


@router.post(
    "",
    name="linkv1.create_link",
    response_model=PublicLinkCreated,
    status_code=201,
    openapi_extra=openapi_json_body(CREATE_LINK_SCHEMA),
)
async def create_link(request: Request) -> Response:
    data = await schema_json(request, PublicCreateLink, CREATE_LINK_SCHEMA)
    token_owner = await current_token(request, "create:links")
    req = data.model_dump(exclude_unset=True)
    owner = await _public_link_owner(request, req, token_owner)
    identifier, alias, reused = await _create_public_link_from_request(request, req, owner, token_owner)
    result = {"id": str(identifier), "alias": alias}
    if not reused:
        result["link"] = request.app.state.settings.public_origin + "/" + alias
    return LegacyJSONResponse(PublicLinkCreated.model_validate(result).model_dump(exclude_unset=True), status_code=201)


@router.patch(
    "/{link_id:ObjectId}",
    name="linkv1.update_link",
    response_model=PublicLinkUpdated,
    responses={404: {"description": "Link not found or already in requested state"}},
    openapi_extra={"x-legacy-methods": ["GET", "HEAD", "PATCH"], **openapi_json_body(UPDATE_LINK_SCHEMA)},
)
async def update_link(request: Request, link_id: str) -> Response:
    data = await schema_json(request, PublicLinkPatch, UPDATE_LINK_SCHEMA)
    owner = await current_token(request, "update:links")
    if owner["type"] != "netid":
        raise ApiProblem(
            403,
            "INSUFFICIENT_PERMISSIONS",
            "You do not have permission to update links",
            details="This operation requires a Super Token",
        )
    db = request.app.state.db
    identifier = ObjectId(link_id)
    try:
        await get_link_info(db, identifier, is_tracking_pixel=False)
    except NoSuchObjectException as error:
        raise ApiProblem(
            404, "NO_SUCH_OBJECT", "Link not found", details="This link does not exist or the id is invalid."
        ) from error
    changes = data.model_dump(exclude_unset=True)
    if changes.get("expiration_time") is not None:
        try:
            changes["expiration_time"] = datetime.fromisoformat(changes["expiration_time"].replace("Z", ""))
        except ValueError as error:
            raise ApiProblem(
                400,
                "INVALID_EXPIRATION_TIME",
                "Invalid expiration_time format",
                details="Provide a valid ISO 8601 datetime string.",
            ) from error
    try:
        await patch_public_link(db, identifier, changes, str(owner["_id"]))
    except NoSuchObjectException as error:
        raise ApiProblem(
            404, "NO_SUCH_OBJECT", "Link not found", details="This link does not exist or has already been deleted."
        ) from error
    return LegacyJSONResponse(PublicLinkUpdated(status="updated"))


@router.get(
    "/{link_id:ObjectId}/qrcode",
    name="linkv1.generate_qrcode",
    response_class=Response,
    responses={
        404: {"description": "Link or owner not found"},
        200: {
            "description": "QR code PNG",
            "content": {"image/png": {"schema": {"type": "string", "format": "binary"}}},
        },
    },
)
async def generate_qrcode(request: Request, link_id: str) -> Response:
    owner = await current_token(request, "read:links")
    db = request.app.state.db
    identifier = ObjectId(link_id)
    try:
        info = await get_link_info(db, identifier, is_tracking_pixel=False)
        actual_owner = await get_owner(db, identifier) if owner["type"] == "org" else None
    except NoSuchObjectException as error:
        raise ApiProblem(
            404, "NO_SUCH_OBJECT", "Link not found", details="This link does not exist or the id is invalid."
        ) from error
    if actual_owner is not None and actual_owner["_id"] != owner["_id"]:
        raise ApiProblem(
            403,
            "ORG_ISNT_OWNER",
            "Organization is not the owner",
            details="The specified organization does not own this link or the id is invalid.",
        )
    alias = info["alias"]
    png = await run_in_threadpool(qr_png, request.app.state.settings.public_origin + "/" + alias)
    return StreamingResponse(
        iter([png]), media_type="image/png", headers={"Content-Disposition": f"attachment; filename={alias}-qrcode.png"}
    )


@router.post(
    "/{org_id:ObjectId}/{link_id:ObjectId}/visits",
    name="linkv1.get_link_visits",
    response_model=PublicVisits,
    responses={404: {"description": "Link not found"}},
    openapi_extra=openapi_json_body(
        {"anyOf": [PublicVisitQuery.model_json_schema(), {"type": "null"}]}, required=False
    ),
)
async def get_link_visits(request: Request, org_id: str, link_id: str) -> Response:
    owner = await current_token(request, "read:links")
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    data: Any = {}
    if content_type == "application/json" or content_type.startswith("application/") and content_type.endswith("+json"):
        try:
            data = await request.json()
        except ValueError:
            data = {}
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise HTTPException(400)
    try:
        query = PublicVisitQuery.model_validate(data)
    except ValidationError as error:
        raise HTTPException(400) from error
    organization = ObjectId(org_id)
    if owner["type"] == "org" and owner["_id"] != organization:
        raise ApiProblem(
            403,
            "LINK_TOKEN_MISMATCH",
            "Link mismatch",
            details="The provided link_id does not match the link associated with your access token",
        )
    db = request.app.state.db
    identifier = ObjectId(link_id)
    try:
        link = await get_link_info(db, identifier)
    except NoSuchObjectException as error:
        raise ApiProblem(
            404, "NO_SUCH_OBJECT", "Link not found", details="This link does not exist or the id is invalid."
        ) from error
    if link["owner"].get("type") != "org" or link["owner"].get("_id") != organization:
        raise ApiProblem(
            403,
            "ORG_ISNT_OWNER",
            "Organization is not the owner",
            details="The specified organization does not own this link or the id is invalid.",
        )

    async def generate() -> AsyncIterator[str]:
        yield '{"visits":['
        first = True
        visitor_ids: OrderedDict[str, ObjectId] = OrderedDict()
        cursor = (
            db.visits.find(visits_query(identifier, mid=query.mid, uid=query.uid)).batch_size(250).max_time_ms(30000)
        )
        async with cursor:
            async for visit in cursor:
                if not first:
                    yield ","
                first = False
                # Same projection as the browser export: no source IP, no unlisted fields.
                row = anonymized_visit(visit, await visitor_id_for(db, str(visit["source_ip"]), visitor_ids))
                yield json.dumps(row, default=json_default, sort_keys=True, separators=(",", ":"))
        yield "]}\n"

    return ClosingAsyncStreamingResponse(generate(), media_type="application/json")
