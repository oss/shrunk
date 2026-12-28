"""Native security review HTTP adapters."""

import json
from collections.abc import AsyncIterator
from fastapi import APIRouter, Request
from shrunk.http import registered_route_paths
from bson import ObjectId
from shrunk.api_errors import ApiProblem
from shrunk.client.exceptions import NoSuchObjectException, InvalidStateChange, BadAliasException, BadLongURLException
from shrunk.client.security_async import reject_link, promote_link
from shrunk.client.security_async import get_unsafe_link_document, get_security_state
from shrunk.client.security_async import toggle_security as toggle_security_state, security_risk_detected
from starlette.responses import Response
from shrunk.api.dependencies import current_user, require_admin
from shrunk.client.security_async import get_number_of_pending_links
from shrunk.models.security import PendingLinks, PendingLinkCount, LinkSecurityStatus, SecurityToggle, SecurityDetection
from shrunk.models.security import ApprovedLink
from shrunk.models.system import EmptyResult
from shrunk.http import ClosingAsyncStreamingResponse, ContractRoute, LegacyJSONResponse, json_default

router = APIRouter(prefix="/api/core/security", route_class=ContractRoute)


@router.get("/pending_links", name="security.get_pending_links", response_model=PendingLinks)
async def get_pending_links(request: Request) -> Response:
    await current_user(request)
    require_admin(request)
    if request.method == "HEAD":
        return Response(content=b"", media_type="application/json")

    async def generate() -> AsyncIterator[str]:
        cursor = request.app.state.db.unsafe_links.find({"status": "pending"}).batch_size(100).max_time_ms(30000)
        async with cursor:
            yield '{"pendingLinks":['
            first = True
            async for link in cursor:
                if not first:
                    yield ","
                first = False
                yield json.dumps(link, default=json_default, sort_keys=True, separators=(",", ":"))
            yield "]}\n"

    return ClosingAsyncStreamingResponse(generate(), media_type="application/json")


@router.get("/pending_links/count", name="security.get_pending_link_count", response_model=PendingLinkCount)
async def get_pending_link_count(request: Request) -> Response:
    await current_user(request)
    require_admin(request)
    count = await get_number_of_pending_links(request.app.state.db)
    return LegacyJSONResponse(PendingLinkCount(pending_links_count=count))


@router.get("/status/{link_id:ObjectId}", name="security.get_link_status", response_model=LinkSecurityStatus)
async def get_link_status(request: Request, link_id: str) -> Response:
    await current_user(request)
    require_admin(request)
    try:
        link = await get_unsafe_link_document(request.app.state.db, ObjectId(link_id))
    except NoSuchObjectException as error:
        raise ApiProblem(404, "PENDING_LINK_NOT_FOUND", "This link is not awaiting review.") from error
    return LegacyJSONResponse(LinkSecurityStatus(title=link["title"], status=link["status"]))


@router.get(
    "/status",
    name="security.get_security_status",
    response_class=Response,
    responses={200: {"description": "Security status", "content": {"text/html": {"schema": {"type": "string"}}}}},
)
async def get_security_status(request: Request) -> Response:
    await current_user(request)
    require_admin(request)
    state = await get_security_state(request.app.state.db, request.app.state.settings)
    return Response(state["latest_status"], media_type="text/html")


@router.patch("/toggle", name="security.toggle_security", response_model=SecurityToggle)
async def toggle_security(request: Request) -> Response:
    await current_user(request)
    require_admin(request)
    status = await toggle_security_state(request.app.state.db, request.app.state.settings)
    return LegacyJSONResponse(SecurityToggle(status=status))


@router.get("/security_test/{long_url:b32}", name="security.security_test", response_model=SecurityDetection)
async def security_test(request: Request, long_url: str) -> Response:
    await current_user(request)
    require_admin(request)
    detected = await security_risk_detected(
        request.app.state.db, long_url, request.app.state.settings, request.app.state.logger
    )
    return LegacyJSONResponse(SecurityDetection(detected=detected))


@router.patch("/reject/{link_id:ObjectId}", name="security.reject", response_model=EmptyResult)
async def reject(request: Request, link_id: str) -> Response:
    netid = await current_user(request)
    require_admin(request)
    try:
        await reject_link(request.app.state.db, netid, ObjectId(link_id))
    except NoSuchObjectException as error:
        raise ApiProblem(404, "PENDING_LINK_NOT_FOUND", "This link is not awaiting review.") from error
    except InvalidStateChange as error:
        raise ApiProblem(409, "INVALID_SECURITY_STATE", "This link can no longer be rejected.") from error
    return LegacyJSONResponse({})


@router.patch("/promote/{link_id:ObjectId}", name="security.promote", response_model=ApprovedLink)
async def promote(request: Request, link_id: str) -> Response:
    netid = await current_user(request)
    require_admin(request)
    try:
        identifier = await promote_link(
            request.app.state.db,
            netid,
            ObjectId(link_id),
            request.app.state.settings,
            request.app.state.logger,
            route_paths=registered_route_paths(request.app),
        )
    except NoSuchObjectException as error:
        raise ApiProblem(404, "PENDING_LINK_NOT_FOUND", "This link is not awaiting review.") from error
    except InvalidStateChange as error:
        raise ApiProblem(409, "INVALID_SECURITY_STATE", "This link can no longer be approved.") from error
    except BadAliasException as error:
        raise ApiProblem(409, "ALIAS_UNAVAILABLE", "The requested alias is no longer available.") from error
    except BadLongURLException as error:
        raise ApiProblem(400, "INVALID_LONG_URL", "The destination URL is no longer allowed.") from error
    return LegacyJSONResponse(ApprovedLink.model_validate({"_id": identifier}))
