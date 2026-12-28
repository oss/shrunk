"""Native public redirects and tracking delivery."""

from fastapi import APIRouter, Request
from starlette.responses import Response
from starlette.background import BackgroundTask
from werkzeug.utils import redirect, send_file
from werkzeug.exceptions import RequestedRangeNotSatisfiable
from pathlib import Path
from shrunk.http import ContractRoute, LegacyJSONResponse, query_value, error_response
from shrunk.client.links_async import get_link_info_by_alias, record_visit
from shrunk.client.geoip import GeoipClient
from pymongo.errors import PyMongoError
from shrunk.client.exceptions import NoSuchObjectException
from starlette.concurrency import run_in_threadpool
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode
from typing import Any
import logging
import re

router = APIRouter(route_class=ContractRoute)
logger = logging.getLogger(__name__)


def redirect_response(location: str) -> Response:
    legacy = redirect(location)
    return Response(legacy.get_data(), status_code=legacy.status_code, headers=dict(legacy.get_wsgi_headers({})))


@router.get("/", name="_redirect_to_real_index")
async def redirect_to_real_index() -> Response:
    return redirect_response("/app/")


@router.get("/{alias}/manage", name="_serve_shortened_links_manage")
async def serve_shortened_links_manage(request: Request, alias: str) -> Response:
    db = request.app.state.db
    link = await get_link_info_by_alias(db, alias)
    if link is None:
        link = await get_link_info_by_alias(db, alias.lower())
    if link is None:
        return LegacyJSONResponse({"message": "Link not found"}, 404)
    return redirect_response(f"/app/links/{link['_id']}")


async def location_codes(request: Request, ip: str) -> tuple[str | None, str | None]:
    async with request.app.state.geoip_lock:
        geoip: GeoipClient | None = request.app.state.geoip
        if geoip is None:
            geoip = await run_in_threadpool(GeoipClient, GEOLITE_PATH=request.app.state.settings.geolite_path)
            request.app.state.geoip = geoip
    return await run_in_threadpool(geoip.get_location_codes, ip)


async def new_tracking_id(request: Request) -> str:
    return str((await request.app.state.db.tracking_ids.insert_one({})).inserted_id)


async def tracking_id_for(request: Request) -> str:
    value = request.cookies.get("shrunkid", "")
    return value if re.fullmatch(r"[0-9a-f]{24}", value) else await new_tracking_id(request)


def set_tracking_cookie(request: Request, response: Response, tracking_id: str) -> None:
    secure = request.url.scheme == "https" or request.app.state.settings.session_cookie_secure
    response.set_cookie(
        "shrunkid",
        tracking_id,
        max_age=31536000,
        httponly=True,
        secure=secure,
        samesite="none" if secure else "lax",
    )


async def record_link_visit(
    request: Request,
    link: dict[str, Any],
    tracking_id: str,
    mid: str | None = None,
    uid: str | None = None,
    source: str | None = None,
) -> None:
    ip = request.client.host if request.client else ""
    try:
        state, country = await location_codes(request, ip)
    except Exception:  # pylint: disable=broad-exception-caught
        # A missing or unreadable GeoIP database must not stop redirects; the visit is recorded without a location.
        logger.exception("GeoIP lookup failed for link %s", link["_id"])
        state, country = None, None
    visit: dict[str, Any] = {
        "link_id": link["_id"],
        "alias": link["alias"],
        "tracking_id": tracking_id,
        "source_ip": ip,
        "time": datetime.now(timezone.utc),
        "user_agent": request.headers.get("User-Agent"),
        "referer": request.headers.get("Referer"),
        "state_code": state,
        "country_code": country,
    }
    for key, value in (("mid", mid), ("uid", uid), ("source", source)):
        if value:
            visit[key] = value
    try:
        await record_visit(request.app.state.db, visit)
    except PyMongoError, NoSuchObjectException:
        # The visit transaction rolls back as a unit, so counters stay consistent; the redirect must still work.
        logger.exception("Failed to record visit for link %s", link["_id"])


@router.get("/{alias}", name="_serve_shortened_links")
async def serve_shortened_links(request: Request, alias: str) -> Response:
    db = request.app.state.db
    link = await get_link_info_by_alias(db, alias)
    if link is None:
        alias = alias.lower()
        link = await get_link_info_by_alias(db, alias)
    if link is None:
        return LegacyJSONResponse({"message": "Link not found1"}, 404)
    expiration = link.get("expiration_time")
    valid = not expiration or datetime.now(timezone.utc) < expiration
    if valid and link.get("is_tracking_pixel_link", False):
        if link.get("is_trackingpixel_legacy_endpoint", True):
            return redirect_response(f"/api/core/t/{alias}")
        return LegacyJSONResponse({"message": "Link not found2"}, 404)
    long_url = link["long_url"] if valid else None
    if long_url is None:
        return LegacyJSONResponse({"message": "Link not found3"}, 404)
    domain = request.headers.get("Host", "").split(".")[0]
    if domain.startswith("localhost"):
        domain = "localhost"
    if domain not in {"localhost", "go", "shrunk"} and domain != link.get("domain", ""):
        return LegacyJSONResponse({"message": "Domain not found"}, 404)
    tracking_id = await tracking_id_for(request)
    mid, uid, source = None, None, None
    if request.scope["query_string"]:
        separator = "&" if "?" in long_url else "?"
        params = dict(parse_qsl(request.scope["query_string"].decode("utf-8").replace("&amp;", "&")))
        mid, uid, source = params.pop("mid", None), params.pop("uid", None), params.pop("source", None)
        long_url = f"{long_url}{separator if params else ''}{urlencode(params)}"
    if source != "qr":
        source = None
    if "://" not in long_url:
        long_url = f"http://{long_url}"
    response = redirect_response(long_url)
    response.background = BackgroundTask(record_link_visit, request, link, tracking_id, mid, uid, source)
    set_tracking_cookie(request, response, tracking_id)
    return response


def pixel_response(extension: str, environ: dict[str, Any]) -> Response:
    legacy = send_file(
        f"./static/img/pixel.{extension}",
        environ,
        mimetype=f"image/{extension}",
        _root_path=str(Path(__file__).resolve().parents[1]),
    )
    try:
        legacy.headers["X-Image-Name"] = f"pixel.{extension}"
        legacy.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        legacy.headers["Pragma"] = "no-cache"
        legacy.headers["Expires"] = "0"
        body = b"".join(legacy.get_app_iter(environ))
        return Response(body, status_code=legacy.status_code, headers=dict(legacy.get_wsgi_headers(environ)))
    finally:
        legacy.close()


@router.get(
    "/api/core/t/{tracking_pixel}",
    name="_serve_tracking_pixel",
    response_class=Response,
    responses={
        200: {
            "description": "Tracking pixel",
            "content": {
                "image/gif": {"schema": {"type": "string", "format": "binary"}},
                "image/png": {"schema": {"type": "string", "format": "binary"}},
            },
        },
        304: {"description": "Not modified"},
    },
    openapi_extra={
        "parameters": [
            {"name": "mid", "in": "query", "required": False, "schema": {"type": "string"}},
            {"name": "uid", "in": "query", "required": False, "schema": {"type": "string"}},
        ]
    },
)
async def serve_tracking_pixel(request: Request, tracking_pixel: str) -> Response:
    extension = tracking_pixel.rsplit(".", 1)[-1].lower() if "." in tracking_pixel else "gif"
    if extension not in {"gif", "png"}:
        return Response("Bad Request. Invalid file extension.", 400, media_type="text/html")
    db = request.app.state.db
    link = await get_link_info_by_alias(db, tracking_pixel)
    if link is None:
        tracking_pixel = tracking_pixel.lower()
        link = await get_link_info_by_alias(db, tracking_pixel)
    expiration = link.get("expiration_time") if link is not None else None
    if (
        link is None
        or not link.get("is_tracking_pixel_link", False)
        or (expiration and datetime.now(timezone.utc) >= expiration)
    ):
        return Response("There was an error trying to find your tracking pixel.", 404, media_type="text/html")
    tracking_id = await tracking_id_for(request)
    environ = {
        "REQUEST_METHOD": request.method,
        **{f"HTTP_{key.upper().replace('-', '_')}": value for key, value in request.headers.items()},
    }
    try:
        response = await run_in_threadpool(pixel_response, extension, environ)
    except RequestedRangeNotSatisfiable as error:
        headers = dict(error.get_headers())
        headers.pop("Content-Type", None)
        response = error_response(request, 416, headers)
    else:
        set_tracking_cookie(request, response, tracking_id)
    response.background = BackgroundTask(
        record_link_visit, request, link, tracking_id, query_value(request, "mid"), query_value(request, "uid")
    )
    return response
