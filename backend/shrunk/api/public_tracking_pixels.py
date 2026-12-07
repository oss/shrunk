"""Native public tracking-pixel operations with the existing v1 contract."""

from shrunk.http import registered_route_paths

from bson import ObjectId
from fastapi import APIRouter, Request
from starlette.responses import Response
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
from bson.errors import InvalidId
from shrunk.client.links_async import get_public_link, create_public_link
from shrunk.api.public_organizations import stream_public_org_links
from shrunk.http import ContractRoute, LegacyJSONResponse, openapi_json_body
from shrunk.models.public_link import (
    PublicLink,
    PublicLinks,
    PublicCreateTrackingPixel,
    PublicLinkCreated,
    CREATE_TRACKING_PIXEL_SCHEMA,
)

router = APIRouter(prefix="/api/v1/tracking-pixels", route_class=ContractRoute)


@router.get(
    "/{org_id:ObjectId}/{link_id:ObjectId}",
    name="trackingpixelv1.get_tracking_pixel",
    response_model=PublicLink,
    responses={404: {"description": "Tracking pixel or owner not found"}},
)
async def get_tracking_pixel(request: Request, org_id: str, link_id: str) -> Response:
    owner = await current_token(request, "read:tracking-pixels")
    identifier = ObjectId(org_id)
    if owner["type"] == "org" and owner["_id"] != identifier:
        raise ApiProblem(
            403,
            "ORG_TOKEN_MISMATCH",
            "Organization mismatch",
            details="The provided organization_id does not match the organization associated with your access token",
        )
    try:
        link = await get_public_link(request.app.state.db, ObjectId(link_id), True)
    except NoSuchObjectException as error:
        raise ApiProblem(
            404,
            "NO_SUCH_OBJECT",
            "Tracking pixel link not found",
            details="This tracking pixel link does not exist or the ID is invalid.",
        ) from error
    if link["owner"]["_id"] != identifier:
        raise ApiProblem(
            403,
            "ORG_ISNT_OWNER",
            "Organization is not the owner",
            details="The specified organization does not own this link or the id is invalid.",
        )
    return LegacyJSONResponse(PublicLink.model_validate(link))


@router.get(
    "/{org_id:ObjectId}",
    name="trackingpixelv1.get_org_tracking_pixels",
    response_model=PublicLinks,
    responses={404: {"description": "Organization owner not found"}},
)
async def get_org_tracking_pixels(request: Request, org_id: str) -> Response:
    owner = await current_token(request, "read:tracking-pixels")
    identifier = ObjectId(org_id)
    if owner["type"] == "org" and owner["_id"] != identifier:
        raise ApiProblem(
            403,
            "ORG_TOKEN_MISMATCH",
            "Organization mismatch",
            details="The provided organization_id does not match the organization associated with your access token",
        )
    return await stream_public_org_links(request, identifier, pixels=True)


@router.post(
    "",
    name="trackingpixelv1.create_tracking_pixel",
    response_model=PublicLinkCreated,
    status_code=201,
    openapi_extra=openapi_json_body(CREATE_TRACKING_PIXEL_SCHEMA),
)
async def create_tracking_pixel(request: Request) -> Response:
    data = await schema_json(request, PublicCreateTrackingPixel, CREATE_TRACKING_PIXEL_SCHEMA)
    token_owner = await current_token(request, "create:tracking-pixels")
    org_id: str | ObjectId | None = data.organization_id
    if org_id is not None:
        try:
            ObjectId(org_id)
        except InvalidId as error:
            raise ApiProblem(
                403,
                "INVALID_ORG_ID_FORMAT",
                "Organization_id is not a valid ObjectId",
                details="The provided organization_id is not a valid ObjectId",
            ) from error
    if token_owner["type"] == "netid":
        if org_id is None:
            raise ApiProblem(
                400,
                "MISSING_FIELD",
                "Missing required field: organization_id",
                details="Provide organization_id in the request body.",
            )
    elif org_id is None:
        org_id = token_owner["_id"]
    elif ObjectId(org_id) != token_owner["_id"]:
        raise ApiProblem(
            403,
            "ORG_TOKEN_MISMATCH",
            "Organization mismatch",
            details="The provided organization_id does not match the organization associated with your access token",
        )
    try:
        identifier, alias, _reused = await create_public_link(
            request.app.state.db,
            data.title or "Untitled Link",
            "http://example.com",
            None,
            None,
            {"_id": ObjectId(org_id), "type": "org"},
            request.client.host if request.client else "",
            request.app.state.settings,
            request.app.state.logger,
            route_paths=registered_route_paths(request.app),
            created_with_super_token=token_owner["type"] == "netid",
            is_tracking_pixel=True,
            extension=data.tracking_pixel_extension or ".png",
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
    return LegacyJSONResponse(
        PublicLinkCreated(id=str(identifier), alias=alias).model_dump(exclude_unset=True), status_code=201
    )
