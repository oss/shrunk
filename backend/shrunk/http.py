"""Existing wire serialization and error contracts for the ASGI candidate."""

from datetime import datetime
from copy import deepcopy
import base64
import binascii
import json
import hashlib
import re
import warnings
from typing import Any
from collections.abc import Mapping

from bson import ObjectId
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from starlette.routing import Match
from starlette.types import Scope
from starlette.convertors import Convertor, PathConvertor, register_url_convertor
from pydantic import BaseModel
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, Response
from starlette.responses import StreamingResponse
from starlette.types import Receive, Send
from anyio import CancelScope
from werkzeug.exceptions import HTTPException as WerkzeugHTTPException, default_exceptions

from shrunk.api_errors import ApiProblem, http_error_payload
from pymongo.errors import PyMongoError


class ClosingAsyncStreamingResponse(StreamingResponse):
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            close = getattr(self.body_iterator, "aclose", None)
            if close is not None:
                with CancelScope(shield=True):
                    await close()


def install_stable_operation_ids(application: FastAPI, session_routers: list[Any]) -> None:
    original_openapi = application.openapi
    session_operations = {
        (route.path_format, method.lower())
        for router in session_routers
        for route in router.routes
        if isinstance(route, APIRoute)
        for method in route.methods or ()
        if method != "OPTIONS"
    }

    def openapi() -> dict[str, Any]:
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="Duplicate Operation ID .*", category=UserWarning)
            schema = original_openapi()
        request_bodies = {
            (route.path_format, method.lower()): route.openapi_extra["requestBody"]
            for route in application.state.contract_routes
            if isinstance(route, APIRoute) and route.openapi_extra and "requestBody" in route.openapi_extra
            for method in route.methods or ()
        }
        components = schema.setdefault("components", {})
        components.setdefault("securitySchemes", {})["BearerAuth"] = {"type": "http", "scheme": "bearer"}
        components["securitySchemes"]["SessionCookie"] = {
            "type": "apiKey",
            "in": "cookie",
            "name": application.state.settings.session_cookie_name,
        }
        for path, item in schema.get("paths", {}).items():
            readable = re.sub(r"[^a-zA-Z0-9]+", "_", path).strip("_")
            digest = hashlib.sha256(path.encode()).hexdigest()[:12]
            for method, operation in item.items():
                if method in {"get", "put", "post", "delete", "options", "head", "patch", "trace"}:
                    if (path, method) in request_bodies:
                        # FastAPI's OpenAPI model coerces numeric schema bounds to floats.
                        operation["requestBody"] = deepcopy(request_bodies[path, method])
                    operation["operationId"] = f"{method}_{readable}_{digest}"
                    testing_body = operation.pop("x-shrunk-testing-request-body", None)
                    if testing_body is not None and application.state.settings.testing and method != "options":
                        operation["requestBody"] = testing_body
                    if method == "options":
                        operation.pop("requestBody", None)
                        operation.pop("security", None)
                        operation["responses"] = {"200": {"description": "Allowed methods"}}
                    if path.startswith("/api/core/") and method != "options":
                        operation.setdefault("responses", {}).pop("422", None)
                    if (path, method) in session_operations:
                        operation["security"] = [{"SessionCookie": []}]
                    if path.startswith("/api/core/") and operation.get("security") == [{"SessionCookie": []}]:
                        responses = operation.setdefault("responses", {})
                        for status, description in (
                            ("401", "Authentication required"),
                            ("403", "Insufficient permission"),
                            *((("413", "Request body too large"),) if "requestBody" in operation else ()),
                        ):
                            response = responses.setdefault(status, {"description": description})
                            response.setdefault(
                                "content",
                                {
                                    "application/json": {"schema": {"type": "object"}},
                                    "text/html": {"schema": {"type": "string"}},
                                },
                            )
                    if path.startswith("/api/v1/") or path == "/api/v1":
                        if method != "options":
                            operation["security"] = [{"BearerAuth": []}]
                            responses = operation.setdefault("responses", {})
                            responses.pop("422", None)
                            error_schema = {
                                "type": "object",
                                "required": ["error"],
                                "properties": {
                                    "error": {
                                        "type": "object",
                                        "required": ["code", "message"],
                                        "properties": {
                                            "code": {"type": "string"},
                                            "message": {"type": "string"},
                                            "details": {"type": "string"},
                                        },
                                    }
                                },
                            }
                            responses.setdefault(
                                "400",
                                {
                                    "description": "Invalid request",
                                    "content": {
                                        "text/html": {"schema": {"type": "string"}},
                                        "application/json": {"schema": error_schema},
                                    },
                                },
                            )
                            for status, description in (
                                ("404", "Resource not found"),
                                ("409", "Conflict"),
                            ):
                                if status in responses:
                                    responses[status].setdefault("description", description)
                                    responses[status].setdefault(
                                        "content",
                                        {
                                            "application/json": {"schema": error_schema},
                                            "text/html": {"schema": {"type": "string"}},
                                        },
                                    )
                            for status, description in (
                                ("401", "Invalid or missing token"),
                                ("403", "Insufficient permission"),
                            ):
                                responses.setdefault(
                                    status,
                                    {
                                        "description": description,
                                        "content": {"application/json": {"schema": error_schema}},
                                    },
                                )
                            for status, description in (
                                ("413", "Request body too large"),
                                ("429", "Rate limited"),
                                ("503", "Security service unavailable"),
                            ):
                                responses.setdefault(
                                    status,
                                    {
                                        "description": description,
                                        "content": {"application/json": {"schema": error_schema}},
                                    },
                                )
                            for status in ("429", "503"):
                                responses[status].setdefault("headers", {})["Retry-After"] = {
                                    "description": "Seconds before retrying",
                                    "schema": {"type": "string"},
                                }
                    if method == "head":
                        for response in operation.get("responses", {}).values():
                            response.pop("content", None)
        return schema

    setattr(application, "openapi", openapi)


def openapi_json_body(schema: dict[str, Any], *, required: bool = True) -> dict[str, Any]:
    definitions = schema.get("$defs", {})

    def inline(value: Any) -> Any:
        if isinstance(value, list):
            return [inline(item) for item in value]
        if isinstance(value, dict):
            ref = value.get("$ref", "")
            if ref.startswith("#/$defs/"):
                return inline(
                    {**definitions[ref.removeprefix("#/$defs/")], **{k: v for k, v in value.items() if k != "$ref"}}
                )
            return {key: inline(item) for key, item in value.items() if key != "$defs"}
        return value

    return {"requestBody": {"required": required, "content": {"application/json": {"schema": inline(schema)}}}}


def openapi_core_body(schema: dict[str, Any], *, unsupported_media: bool = False) -> dict[str, Any]:
    responses = {
        "400": {"description": "Invalid request"},
        "401": {"description": "Authentication required"},
        "403": {"description": "Insufficient permission"},
    }
    if unsupported_media:
        responses["415"] = {"description": "Unsupported media type"}
    return {**openapi_json_body(schema), "security": [{"SessionCookie": []}], "responses": responses}


def openapi_query_parameters(*names: str) -> dict[str, Any]:
    return {
        "parameters": [{"name": name, "in": "query", "required": False, "schema": {"type": "string"}} for name in names]
    }


def json_default(value: Any) -> Any:
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, BaseModel):
        return value.model_dump(mode="python", by_alias=True)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


class LegacyJSONResponse(JSONResponse):
    def render(self, content: Any) -> bytes:
        return (json.dumps(content, default=json_default, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def registered_route_paths(application: FastAPI) -> tuple[str, ...]:
    def paths(routes: list[Any], prefix: str = "") -> list[str]:
        result = []
        for route in routes:
            # FastAPI retains included routers instead of flattening their routes.
            if hasattr(route, "original_router"):
                result.extend(paths(route.original_router.routes, prefix + route.include_context.prefix))
            elif hasattr(route, "path"):
                result.append(prefix + route.path)
        return result

    return tuple(paths(application.routes))


def allowed_methods(request: Request) -> set[str]:
    methods: set[str] = set()
    for route in [*request.app.state.contract_routes, *request.app.routes]:
        if not isinstance(route, APIRoute):
            continue
        scope = {**request.scope, "method": "--"} if request.method == "OPTIONS" else request.scope
        match = APIRoute.matches(route, scope) if request.method == "OPTIONS" else route.matches(scope)
        if match[0] in {Match.FULL, Match.PARTIAL}:
            methods.update(route.methods or ())
            # Preserve Flask's shared-path Allow header while its individual
            # operations are being ported in separate commits.
            extra = route.openapi_extra or {}
            methods.update(extra.get("x-legacy-allow", {}).get(request.method, extra.get("x-legacy-methods", [])))
    return methods


class Base32Convertor(Convertor[str]):
    regex = "[^/]+"

    def convert(self, value: str) -> str:
        return value

    def to_string(self, value: str) -> str:
        return base64.b32encode(value.encode()).decode()


class ObjectIdConvertor(Convertor[str]):
    regex = "[^/]+"

    def convert(self, value: str) -> str:
        return value

    def to_string(self, value: str) -> str:
        return str(value)


class HexTokenConvertor(Convertor[Any]):
    regex = "[^/]+"

    def convert(self, value: str) -> str:
        return value

    def to_string(self, value: Any) -> str:
        return value.hex() if isinstance(value, bytes) else str(value)


class LegacyPathConvertor(PathConvertor):
    regex = "[^/].*"


register_url_convertor("legacy_path", LegacyPathConvertor())
register_url_convertor("b32", Base32Convertor())
register_url_convertor("ObjectId", ObjectIdConvertor())
register_url_convertor("hex_token", HexTokenConvertor())


class ContractRoute(APIRoute):
    """Flask's automatic OPTIONS and HEAD behavior without running the handler for OPTIONS."""

    def __init__(self, *args: Any, **kwargs: Any):
        methods = set(kwargs.get("methods") or {"GET"})
        if "GET" in methods:
            methods.add("HEAD")
        methods.add("OPTIONS")
        kwargs["methods"] = methods
        super().__init__(*args, **kwargs)

    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        match, child_scope = super().matches(scope)
        if match != Match.NONE:
            for name, converter in self.param_convertors.items():
                if isinstance(converter, (Base32Convertor, ObjectIdConvertor, HexTokenConvertor)):
                    try:
                        raw = child_scope["path_params"][name]
                        if isinstance(converter, Base32Convertor):
                            decoded = base64.b32decode(raw).decode("utf-8")
                        elif isinstance(converter, HexTokenConvertor):
                            if len(binascii.unhexlify(raw)) != 16:
                                raise ValueError("Token should be 16 bytes in length")
                            decoded = raw
                        elif ObjectId.is_valid(raw):
                            decoded = raw
                        else:
                            raise ValueError("Invalid ObjectId")
                    except ValueError, binascii.Error, UnicodeDecodeError:
                        if match == Match.FULL:
                            return Match.NONE, {}
                        # Werkzeug validates converters on the first rule whose
                        # method matches. Later shared-path rules are not tried.
                        application = scope.get("app")
                        for route in getattr(getattr(application, "state", None), "contract_routes", []):
                            if route.name == self.name:
                                break
                            if route.path == self.path and APIRoute.matches(route, scope)[0] == Match.FULL:
                                return Match.NONE, {}
                    else:
                        if match == Match.FULL:
                            child_scope["path_params"][name] = decoded
        return match, child_scope

    def get_route_handler(self) -> Any:
        handler = super().get_route_handler()

        async def compatible_handler(request: Request) -> Response:
            await record_endpoint_visit(request, self.name)
            if request.method == "OPTIONS":
                return Response(
                    "", media_type="text/html", headers={"Allow": ", ".join(sorted(allowed_methods(request)))}
                )
            return await handler(request)

        return compatible_handler


async def record_endpoint_visit(request: Request, endpoint: str) -> None:
    if endpoint in {"health.health", "health.ready"} or getattr(request.state, "endpoint_visit_recorded", False):
        return
    request.state.endpoint_visit_recorded = True
    incoming_netid = getattr(request.state, "incoming_netid", None)
    try:
        await request.app.state.db.endpoint_statistics.find_one_and_update(
            {"endpoint": endpoint, "netid": incoming_netid},
            {"$set": {"endpoint": endpoint, "netid": incoming_netid}, "$inc": {"count": 1}},
            upsert=True,
        )
    except PyMongoError:
        request.app.state.logger.exception("Unable to record endpoint visit")


def query_value(request: Request, key: str, default: str | None = None) -> str | None:
    # Flask takes the first value when a query parameter occurs more than once.
    values = request.query_params.getlist(key)
    return values[0] if values else default


def core_request(request: Request) -> bool:
    return request.url.path == "/api/core" or request.url.path.startswith("/api/core/")


def error_response(request: Request, status: int, headers: Mapping[str, str] | None = None) -> Response:
    if core_request(request):
        payload = (
            {
                "error": {
                    "code": "INTERNAL_SERVER_ERROR",
                    "message": "The server could not complete this request. Please try again.",
                }
            }
            if status == 500
            else http_error_payload(status)
        )
        if status == 500:
            return LegacyJSONResponse(payload, status_code=status, headers=headers)
        # Flask HTTPException responses use json.dumps, not jsonify's compact
        # representation; retain their bytes and therefore Content-Length.
        return Response(
            json.dumps(payload, default=json_default, sort_keys=True),
            status_code=status,
            headers=headers,
            media_type="application/json",
        )
    error = default_exceptions.get(status, default_exceptions[500])()
    return Response(error.get_body(), status_code=status, headers=headers, media_type="text/html")


def install_error_handlers(app: FastAPI) -> None:
    from shrunk.client.exceptions import SecurityServiceUnavailable

    @app.exception_handler(SecurityServiceUnavailable)
    async def security_unavailable(_request: Request, _error: SecurityServiceUnavailable) -> Response:
        return LegacyJSONResponse(
            ApiProblem(
                503, "SECURITY_SERVICE_UNAVAILABLE", "The destination security check is temporarily unavailable."
            ).to_dict(),
            status_code=503,
            headers={"Retry-After": "60"},
        )

    @app.exception_handler(ApiProblem)
    async def problem(_request: Request, error: ApiProblem) -> Response:
        return LegacyJSONResponse(error.to_dict(), status_code=error.status_code)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, error: HTTPException) -> Response:
        headers = dict(error.headers or {})
        if error.status_code == 405:
            headers["Allow"] = ", ".join(sorted(allowed_methods(request)))
        return error_response(request, error.status_code, headers)

    @app.exception_handler(WerkzeugHTTPException)
    async def werkzeug_error(request: Request, error: WerkzeugHTTPException) -> Response:
        headers = dict(error.get_headers())
        headers.pop("Content-Type", None)
        return error_response(request, error.code or 500, headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError) -> Response:
        if core_request(request):
            body_errors = [item for item in error.errors() if item["loc"][0] == "body"]
            media_type = request.headers.get("content-type", "").split(";")[0]
            if body_errors and (
                any(item["type"] == "json_invalid" for item in body_errors)
                or error.body is None
                or not (media_type == "application/json" or media_type.endswith("+json"))
            ):
                return LegacyJSONResponse(
                    ApiProblem(400, "INVALID_JSON", "The request body must contain valid JSON.").to_dict(),
                    status_code=400,
                )
            fields = {
                ".".join(str(part) for part in item["loc"][1:]) or "_form": item["msg"] for item in error.errors()
            }
            return LegacyJSONResponse(
                ApiProblem(400, "INVALID_REQUEST", "Some submitted information is invalid.", fields=fields).to_dict(),
                status_code=400,
            )
        return error_response(request, 400)

    @app.exception_handler(Exception)
    async def internal_error(request: Request, error: Exception) -> Response:
        app.state.logger.error(
            "request failed with an unhandled exception",
            exc_info=(type(error), error, error.__traceback__),
            extra={
                "event_type": "error",
                "action": "request",
                "outcome": "failure",
                "error_type": type(error).__name__,
            },
        )
        return error_response(request, 500)
