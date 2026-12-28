"""The Shrunk ASGI application."""

from contextlib import asynccontextmanager
from asyncio import Lock
import logging
import re
import time
from typing import Any, cast
from collections.abc import AsyncIterator
from starlette.types import Message
from uuid import uuid4
from datetime import datetime, timezone
from urllib.parse import urlsplit

from fastapi import APIRouter, FastAPI, Request
from pymongo import AsyncMongoClient
from pymongo.errors import PyMongoError
from starlette.datastructures import MutableHeaders
from starlette.concurrency import run_in_threadpool
from starlette.middleware.sessions import SessionMiddleware

from shrunk.api.system import router
from shrunk.api.outlook import router as outlook_router
from shrunk.api.assets import router as assets_router
from shrunk.api.security_native import router as security_router
from shrunk.api.requests import router as request_router, email_router as access_request_router
from shrunk.api.identity import router as user_router
from shrunk.api.roles import router as role_router
from shrunk.api.organizations import router as org_router
from shrunk.api.links import router as link_router
from shrunk.api.administration import router as admin_router
from shrunk.api.searches import router as search_router
from shrunk.api.redirects import router as redirect_router
from shrunk.api.public_organizations import router as public_org_router
from shrunk.api.public_links import router as public_link_router
from shrunk.api.public_tracking_pixels import router as public_pixel_router
from shrunk.api.public_users import router as public_user_router
from shrunk.api.session import router as session_router, dev_router, sso_login
from shrunk.http import ContractRoute, LegacyJSONResponse, error_response, install_error_handlers
from shrunk.http import install_stable_operation_ids, record_endpoint_visit
from shrunk.logging import configure_logging, request_context
from shrunk.settings import Settings, load_settings
from shrunk.util.mail import Mail
from shrunk.api_errors import http_error_payload
from shrunk.auth import bearer_token
from shrunk.rate_limit import client_ip, consume_limit

MAX_REQUEST_BYTES = 64 * 1024
IP_REQUESTS_PER_MINUTE = 1200
USER_REQUESTS_PER_MINUTE = 600
TOKEN_REQUESTS_PER_MINUTE = 600


class ConfiguredSessionMiddleware(SessionMiddleware):
    def __init__(self, *args: Any, httponly: bool = True, **kwargs: Any):
        super().__init__(*args, **kwargs)
        if not httponly:
            self.security_flags = self.security_flags.replace("httponly; ", "")


def safe_log_path(path: str) -> str:
    for prefix in ("/api/core/access_request/", "/api/core/request/resolve/"):
        if path.startswith(prefix):
            return prefix + "[redacted]"
    return path


class RequestSizeLimit:
    def __init__(self, app: Any, limit: int):
        self.app = app
        self.limit = limit

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def reject() -> None:
            response = LegacyJSONResponse(
                http_error_payload(413),
                status_code=413,
                headers={
                    "X-Content-Type-Options": "nosniff",
                    "X-Frame-Options": "DENY",
                    "Referrer-Policy": "strict-origin-when-cross-origin",
                },
            )
            await response(scope, receive, send)

        lengths = [value for key, value in scope.get("headers", []) if key.lower() == b"content-length"]
        if len(lengths) == 1 and lengths[0].isdigit():
            length = lengths[0].lstrip(b"0") or b"0"
            if len(length) > len(str(self.limit)) or (len(length) == len(str(self.limit)) and int(length) > self.limit):
                await reject()
                return
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > self.limit:
                await reject()
                return
            body.extend(chunk)
            if not message.get("more_body", False):
                break

        delivered = False

        async def replay() -> Message:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return cast(Message, await receive())

        await self.app(scope, replay, send)


class RequestMiddleware:
    def __init__(self, app: Any, application: FastAPI):
        self.app = app
        self.application = application

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        session = scope["session"]
        request_id = request.headers.get("X-Request-ID") or str(uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        context = {
            "request_id": request_id,
            "method": request.method,
            "path": safe_log_path(request.url.path),
            "remote_addr": request.client.host if request.client else None,
        }
        token = request_context.set(context)
        started = time.perf_counter()
        response_started = False
        logger = self.application.state.logger

        async def send_response(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                route = scope.get("route")
                endpoint = getattr(route, "name", "error")
                if route is not None and request.method not in route.methods:
                    endpoint = "error"  # A method mismatch has no matched endpoint.
                context["path"] = safe_log_path(getattr(route, "path", request.url.path))
                session = scope["session"]
                if endpoint not in {"health.health", "health.ready"} and not getattr(session, "accessed", False):
                    MutableHeaders(scope=message).add_vary_header("Cookie")
                user = session.get("user")
                netid = user.get("netid") if isinstance(user, dict) else None
                if netid:
                    context["actor"] = netid
                await record_endpoint_visit(request, endpoint)
                status = message["status"]
                mutation = request.method in {"POST", "PUT", "PATCH", "DELETE"}
                if mutation or status >= 400:
                    logger.info(
                        "request completed",
                        extra={
                            "event_type": "audit" if mutation else "security",
                            "action": "request",
                            "operation": request.method,
                            "status_code": status,
                            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                            "outcome": "success" if status < 400 else "failure",
                        },
                    )
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                if "Referrer-Policy" not in headers:
                    headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
                if request.url.path.startswith(("/api/core/access_request/", "/api/core/request/resolve/")):
                    headers["Referrer-Policy"] = "no-referrer"
                    headers["Cache-Control"] = "no-store"
                response_started = True
            if message["type"] == "http.response.body" and request.method == "HEAD":
                message = {**message, "body": b""}
            await send(message)

        try:
            settings = self.application.state.settings
            health_probe = request.url.path in {"/api/core/health", "/api/core/ready"} and request.method in {
                "GET",
                "HEAD",
            }
            authorities = [settings.public_origin] + [
                f"{urlsplit(settings.public_origin).scheme}://{host}" for host in settings.trusted_hosts()
            ]
            hosts = request.headers.getlist("host")
            valid_host = False
            hostname = ""
            if len(hosts) == 1:
                try:
                    parsed = urlsplit("//" + hosts[0])
                    if (
                        parsed.hostname
                        and parsed.username is None
                        and not parsed.path
                        and not parsed.query
                        and not parsed.fragment
                        and (parsed.port is None or parsed.port > 0)
                    ):
                        hostname = parsed.hostname.encode("idna").decode().lower().rstrip(".")
                        valid_host = hostname in settings.trusted_hosts()
                except ValueError, UnicodeError:
                    pass
            # Custom org domains are added at runtime; like Flask, only the first label identifies them.
            # They may only reach redirects; the redirect handler still matches the label to link.domain.
            if (
                not valid_host
                and hostname
                and request.method in {"GET", "HEAD"}
                and re.fullmatch(r"/[^/]+|/api/core/t/[^/]+", request.url.path)
            ):
                valid_host = (
                    await self.application.state.db.organizations.find_one(
                        {"domains.domain": hostname.split(".")[0]}, {"_id": 1}
                    )
                    is not None
                )
            if not health_probe and not valid_host:
                await error_response(request, 400)(scope, receive, send_response)
                return
            public_link_read = (
                request.method in {"GET", "HEAD"}
                and request.url.path != settings.sso_login_url
                and re.fullmatch(r"/(?!api$|app$)[^/]+|/api/core/t/[^/]+", request.url.path)
            )
            check_limits = not (health_probe or public_link_read)

            async def allowed(kind: str, identity: str, limit: int) -> bool:
                try:
                    retry = await consume_limit(
                        self.application.state.db,
                        settings.secret_key.get_secret_value(),
                        kind,
                        identity,
                        limit,
                        datetime.now(timezone.utc),
                    )
                except PyMongoError:
                    await LegacyJSONResponse(http_error_payload(503), status_code=503, headers={"Retry-After": "60"})(
                        scope, receive, send_response
                    )
                    return False
                if retry:
                    await LegacyJSONResponse(
                        http_error_payload(429), status_code=429, headers={"Retry-After": str(retry)}
                    )(scope, receive, send_response)
                    return False
                return True

            if check_limits and not await allowed(
                "ip",
                client_ip(request.client.host if request.client else None),
                IP_REQUESTS_PER_MINUTE * settings.rate_limit_multiplier,
            ):
                return
            if request.url.path.startswith("/api/core/") and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
                origins = request.headers.getlist("origin")
                origin = origins[0] if len(origins) == 1 else None
                fetch_site = request.headers.get("sec-fetch-site")
                confirmation_form = (
                    request.method == "POST"
                    and origin == "null"
                    and re.fullmatch(r"/api/core/access_request/[0-9a-fA-F]{32}/(?:accept|deny)", request.url.path)
                    and request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                    == "application/x-www-form-urlencoded"
                )
                if (
                    len(origins) > 1
                    or (origin is not None and origin not in authorities and not confirmation_form)
                    or fetch_site
                    in {
                        "cross-site",
                        "same-site",
                    }
                ):
                    await error_response(request, 403)(scope, receive, send_response)
                    return
            user = session.get("user")
            if user and request.url.path not in {"/api/core/health", "/api/core/ready"}:
                session_id = session.get("sid")
                valid = (
                    isinstance(user, dict)
                    and session_id
                    and await self.application.state.db.browser_sessions.find_one(
                        {
                            "_id": session_id,
                            "netid": user.get("netid"),
                            "expires_at": {"$gt": datetime.now(timezone.utc)},
                        }
                    )
                )
                # Older sessions did not record whether authenticated SSO attributes qualified independently.
                if valid and not valid.get("independent_eligibility"):
                    netid = user.get("netid")
                    account = await self.application.state.db.users.find_one({"netid": netid}, {"roles.role": 1})
                    roles = {role.get("role") for role in (account or {}).get("roles", [])}
                    if "whitelisted" not in roles and (
                        "guest" not in roles
                        or not await self.application.state.db.organizations.find_one(
                            {"members.netid": netid, "deleted": False}, {"_id": 1}
                        )
                    ):
                        await self.application.state.db.browser_sessions.delete_one({"_id": session_id})
                        valid = None
                if not valid:
                    session.clear()
            # Capture the caller before a login/logout handler changes the session.
            incoming_user = session.get("user")
            scope.setdefault("state", {})["incoming_netid"] = (
                incoming_user.get("netid") if isinstance(incoming_user, dict) else None
            )
            if check_limits:
                netid = scope["state"]["incoming_netid"]
                if isinstance(netid, str) and not await allowed(
                    "user", netid, USER_REQUESTS_PER_MINUTE * settings.rate_limit_multiplier
                ):
                    return
                authorization = request.headers.get("authorization", "")
                bearer = bearer_token(authorization)
                if bearer:
                    bearer = bearer if len(bearer) <= 2048 else "oversized"
                    if not await allowed("token", bearer, TOKEN_REQUESTS_PER_MINUTE * settings.rate_limit_multiplier):
                        return
            await self.app(scope, receive, send_response)
        except Exception as error:
            if response_started:
                raise
            logger.error(
                "request failed with an unhandled exception",
                exc_info=(type(error), error, error.__traceback__),
                extra={
                    "event_type": "error",
                    "action": "request",
                    "outcome": "failure",
                    "error_type": type(error).__name__,
                },
            )
            await error_response(request, 500)(scope, receive, send_response)
        finally:
            request_context.reset(token)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    settings.validate_startup()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        mongo = AsyncMongoClient(**settings.mongo_options(), readPreference="primary", connect=False)
        application.state.mongo = mongo
        application.state.db = mongo[settings.db_name]
        application.state.geoip = None
        application.state.geoip_lock = Lock()
        try:
            yield
        finally:
            try:
                if application.state.geoip is not None:
                    await run_in_threadpool(application.state.geoip.close)
            finally:
                await mongo.close()

    app = FastAPI(
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        redirect_slashes=False,
        default_response_class=LegacyJSONResponse,
    )
    app.state.settings = settings
    app.state.mail = Mail(settings)
    app.state.logger = logging.getLogger("shrunk.fastapi")
    configure_logging(app.state.logger, settings.log_filename)
    install_error_handlers(app)
    login_router = APIRouter(route_class=ContractRoute)
    login_router.add_api_route(settings.sso_login_url, sso_login, methods=["GET"], name="sso_login")
    domain_routers = [
        router,
        user_router,
        role_router,
        org_router,
        link_router,
        admin_router,
        search_router,
        public_org_router,
        public_link_router,
        public_pixel_router,
        public_user_router,
        security_router,
        request_router,
        outlook_router,
        assets_router,
        access_request_router,
        session_router,
        login_router,
    ]
    if settings.dev_logins:
        domain_routers.append(dev_router)
    domain_routers.append(redirect_router)
    for domain_router in domain_routers:
        app.include_router(domain_router)
    install_stable_operation_ids(
        app,
        [
            role_router,
            org_router,
            link_router,
            admin_router,
            search_router,
            security_router,
            request_router,
            access_request_router,
        ],
    )
    # Keep public router objects for matching complete Allow headers.
    app.state.contract_routes = [route for domain_router in domain_routers for route in domain_router.routes]

    app.add_middleware(RequestSizeLimit, limit=MAX_REQUEST_BYTES)
    app.add_middleware(RequestMiddleware, application=app)
    app.add_middleware(
        ConfiguredSessionMiddleware,
        httponly=settings.session_cookie_httponly,
        secret_key=settings.secret_key.get_secret_value(),
        session_cookie=settings.session_cookie_name,
        max_age=settings.session_lifetime_seconds,
        path=settings.session_cookie_path,
        same_site=settings.session_cookie_samesite or "lax",
        https_only=settings.session_cookie_secure,
        domain=settings.session_cookie_domain or None,
    )
    return app
