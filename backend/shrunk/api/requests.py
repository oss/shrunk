"""Native access-request HTTP adapters."""

import secrets
import hashlib
import hmac
import json
from contextlib import aclosing
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import parse_qs

from fastapi import APIRouter, Request, HTTPException
from shrunk.client.exceptions import NoSuchObjectException
from shrunk.client.links_async import check_access_request_permission, resolve_access_request
from starlette.responses import Response
from starlette.concurrency import run_in_threadpool
from shrunk.util.pages import access_request_page, access_request_confirmation_page
from shrunk.api.dependencies import current_user
from shrunk.client.links_async import iter_pending_access_requests
from shrunk.models.access_request import PendingAccessRequest, PendingAccessRequests
from shrunk.http import ClosingAsyncStreamingResponse, ContractRoute

router = APIRouter(prefix="/api/core/request", route_class=ContractRoute)
email_router = APIRouter(prefix="/api/core/access_request", route_class=ContractRoute)
ACCESS_REQUEST_CSP = "default-src 'none'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
SESSION_SECURITY: dict[str, Any] = {"security": [{"SessionCookie": []}]}
HTML_RESPONSE: dict[int | str, dict[str, Any]] = {
    200: {"description": "Access request page", "content": {"text/html": {"schema": {"type": "string"}}}}
}
CONFIRMATION_FORM = {
    **SESSION_SECURITY,
    "requestBody": {
        "required": True,
        "content": {
            "application/x-www-form-urlencoded": {
                "schema": {"type": "object", "required": ["csrf"], "properties": {"csrf": {"type": "string"}}}
            }
        },
    },
}


@router.get("/pending", name="request.get_pending_requests", response_model=PendingAccessRequests)
async def get_pending_requests(request: Request) -> Response:
    netid = await current_user(request)
    if request.method == "HEAD":
        return Response(content=b"", media_type="application/json")

    async def generate() -> AsyncIterator[str]:
        yield '{"requests":['
        first = True
        async with aclosing(iter_pending_access_requests(request.app.state.db, netid)) as rows:
            async for row in rows:
                if not first:
                    yield ","
                first = False
                data = PendingAccessRequest(
                    link_id=str(row["_id"]),
                    title=row["title"],
                    request_token=row["request"]["token"].hex(),
                    requesting_netid=row["request"]["requesting_netid"],
                    request_time=row["request"]["created_at"].isoformat(),
                )
                yield json.dumps(data.model_dump(), sort_keys=True, separators=(",", ":"))
        yield "]}\n"

    return ClosingAsyncStreamingResponse(generate(), media_type="application/json")


async def resolution_response(request: Request, token: str, accepted: bool, *, html: bool = False) -> Response:
    netid = await current_user(request)
    decoded = bytes.fromhex(token)
    db = request.app.state.db
    page = ""
    try:
        if "admin" not in request.state.roles and not await check_access_request_permission(db, decoded, netid):
            raise HTTPException(403)
        if html:
            message = "The access request has been granted." if accepted else "The access request has been denied."
            page = await run_in_threadpool(access_request_page, message, request.app.state.settings.dev_logins)
        await resolve_access_request(db, decoded, accepted)
    except NoSuchObjectException as error:
        raise HTTPException(404) from error
    if html:
        return Response(page, media_type="text/html", headers={"Content-Security-Policy": ACCESS_REQUEST_CSP})
    return Response("", status_code=204, media_type="text/html")


@router.post(
    "/resolve/{token:hex_token}/accept",
    name="request.accept_request",
    status_code=204,
    openapi_extra=SESSION_SECURITY,
)
async def accept_request(request: Request, token: str) -> Response:
    return await resolution_response(request, token, True)


@router.post(
    "/resolve/{token:hex_token}/deny",
    name="request.deny_request",
    status_code=204,
    openapi_extra=SESSION_SECURITY,
)
async def deny_request(request: Request, token: str) -> Response:
    return await resolution_response(request, token, False)


@email_router.get(
    "/{token:hex_token}/accept",
    name="shrunk.accept_access_request",
    response_class=Response,
    responses=HTML_RESPONSE,
    openapi_extra=SESSION_SECURITY,
)
async def accept_access_request(request: Request, token: str) -> Response:
    return await confirmation_response(request, token, True)


@email_router.get(
    "/{token:hex_token}/deny",
    name="shrunk.deny_access_request",
    response_class=Response,
    responses=HTML_RESPONSE,
    openapi_extra=SESSION_SECURITY,
)
async def deny_access_request(request: Request, token: str) -> Response:
    return await confirmation_response(request, token, False)


def confirmation_csrf(request: Request, session_id: str, token: str, accepted: bool) -> str:
    key = request.app.state.settings.secret_key.get_secret_value().encode()
    return hmac.new(key, f"access-request:{session_id}:{token}:{accepted}".encode(), hashlib.sha256).hexdigest()


async def confirmation_response(request: Request, token: str, accepted: bool) -> Response:
    netid = await current_user(request)
    try:
        if "admin" not in request.state.roles and not await check_access_request_permission(
            request.app.state.db, bytes.fromhex(token), netid
        ):
            raise HTTPException(403)
    except NoSuchObjectException as error:
        raise HTTPException(404) from error
    csrf = confirmation_csrf(request, request.session["sid"], token, accepted)
    page = await run_in_threadpool(access_request_confirmation_page, accepted, csrf)
    return Response(
        page,
        media_type="text/html",
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": ACCESS_REQUEST_CSP,
        },
    )


async def confirm_resolution(request: Request, token: str, accepted: bool) -> Response:
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/x-www-form-urlencoded":
        raise HTTPException(403)
    form = parse_qs((await request.body()).decode("utf-8", errors="replace"), keep_blank_values=True)
    submitted = form.get("csrf", [])
    session_id = request.session.get("sid")
    if (
        len(submitted) != 1
        or not isinstance(session_id, str)
        or not secrets.compare_digest(
            submitted[0].encode(),
            confirmation_csrf(request, session_id, token, accepted).encode(),
        )
    ):
        raise HTTPException(403)
    return await resolution_response(request, token, accepted, html=True)


@email_router.post(
    "/{token:hex_token}/accept",
    name="shrunk.confirm_access_request",
    response_class=Response,
    responses=HTML_RESPONSE,
    openapi_extra=CONFIRMATION_FORM,
)
async def confirm_accept_access_request(request: Request, token: str) -> Response:
    return await confirm_resolution(request, token, True)


@email_router.post(
    "/{token:hex_token}/deny",
    name="shrunk.confirm_deny_access_request",
    response_class=Response,
    responses=HTML_RESPONSE,
    openapi_extra=CONFIRMATION_FORM,
)
async def confirm_deny_access_request(request: Request, token: str) -> Response:
    return await confirm_resolution(request, token, False)
