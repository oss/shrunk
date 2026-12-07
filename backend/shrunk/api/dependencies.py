"""Cookie identity and compatible request validation for native domain routers."""

import json
import jsonschema
from shrunk.util.schema import REQUEST_FORMAT_CHECKER
from shrunk.api_errors import ApiProblem
from shrunk.auth import bearer_token
from shrunk.client.access_tokens_async import verify_token
from typing import TypeVar, cast
from shrunk.mongo_schema import MongoRef

from fastapi import Request
from pydantic import BaseModel, ValidationError
from starlette.exceptions import HTTPException
from starlette.concurrency import run_in_threadpool

from shrunk.util.ldap import query_position_info
from shrunk.client.users_async import valid_netid as database_valid_netid

Model = TypeVar("Model", bound=BaseModel)


async def current_user(request: Request) -> str:
    if "user" not in request.session or "netid" not in request.session["user"]:
        request.app.state.logger.warning("authentication required")
        raise HTTPException(401)
    netid = cast(str, request.session["user"]["netid"])
    user = await request.app.state.db.users.find_one({"netid": netid})
    if not user:
        raise HTTPException(401)
    request.state.roles = [role.get("role") for role in user.get("roles", [])]
    if "blacklisted" in request.state.roles:
        request.app.state.logger.warning(f"require_login: user {netid} is blacklisted")
        raise HTTPException(403)
    return netid


def require_admin(request: Request) -> None:
    if "admin" not in request.state.roles:
        raise HTTPException(403)


def has_json_content_type(request: Request) -> bool:
    media_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    return media_type == "application/json" or (media_type.startswith("application/") and media_type.endswith("+json"))


async def user_json(request: Request, model: type[Model]) -> Model:
    if not has_json_content_type(request):
        raise HTTPException(415)
    try:
        return model.model_validate(json.loads(await request.body()))
    except (ValueError, ValidationError) as error:
        raise HTTPException(400) from error


async def valid_netid(request: Request, netid: str) -> bool:
    return await database_valid_netid(
        request.app.state.db,
        netid,
        request.app.state.settings,
        request.app.state.logger,
    )


async def schema_json(request: Request, model: type[Model], schema: dict) -> Model:
    try:
        data = json.loads(await request.body()) if has_json_content_type(request) else None
    except ValueError:
        data = None
    if data is None:
        if request.url.path.startswith("/api/v1/"):
            raise HTTPException(400)
        raise ApiProblem(400, "INVALID_JSON", "The request body must contain valid JSON.")
    try:
        checker = REQUEST_FORMAT_CHECKER
        # Keep legacy wire constraints and error mapping in JSON Schema; Pydantic
        # below still supplies typed models and defaults to domain handlers.
        jsonschema.validate(data, schema, format_checker=checker)
    except jsonschema.exceptions.ValidationError as error:
        if request.url.path.startswith("/api/v1/"):
            raise HTTPException(400) from error
        field = ".".join(str(part) for part in error.absolute_path) or "_form"
        raise ApiProblem(
            400, "INVALID_REQUEST", "Some submitted information is invalid.", fields={field: error.message}
        ) from error
    try:
        return model.model_validate(data)
    except ValidationError as error:
        if request.url.path.startswith("/api/v1/"):
            raise HTTPException(400) from error
        first = error.errors()[0]
        field = ".".join(str(part) for part in first["loc"]) or "_form"
        raise ApiProblem(
            400, "INVALID_REQUEST", "Some submitted information is invalid.", fields={field: first["msg"]}
        ) from error


async def university_guest(request: Request, netid: str) -> bool:
    settings = request.app.state.settings
    if settings.dev_logins and netid.upper().startswith("DEV_"):
        return True
    if not await valid_netid(request, netid):
        return False
    info = await run_in_threadpool(query_position_info, netid, settings=settings, logger=request.app.state.logger)
    return "GUEST" in info.get("employeeType", [])


async def current_token(request: Request, required_permission: str) -> MongoRef:
    header = request.headers.get("authorization")
    if not header:
        raise ApiProblem(
            401,
            "MISSING_AUTHORIZATION",
            "Authorization header is required",
            details="Please provide a valid Bearer token",
        )
    if not header.startswith("Bearer "):
        raise ApiProblem(
            401,
            "INVALID_AUTHORIZATION_FORMAT",
            "Invalid authorization format",
            details="Authorization header must start with 'Bearer '",
        )
    token = bearer_token(header)
    document = await verify_token(request.app.state.db, token) if token else None
    if document is not None:
        owner = document.get("owner", {})
        if owner.get("type") == "org":
            if await request.app.state.db.organizations.find_one({"_id": owner.get("_id"), "deleted": False}) is None:
                document = None
        elif owner.get("type") == "netid":
            owner_id, creator = owner.get("_id"), document.get("created_by")
            if not isinstance(owner_id, str) or not isinstance(creator, str) or not creator:
                document = None
            else:
                for netid in {owner_id, creator}:
                    if (
                        await request.app.state.db.users.find_one(
                            {
                                "netid": netid,
                                "roles.role": "admin",
                                "roles": {"$not": {"$elemMatch": {"role": "blacklisted"}}},
                            }
                        )
                        is None
                    ):
                        document = None
                        break
        else:
            document = None
    if document is None:
        raise ApiProblem(
            401, "INVALID_TOKEN", "Invalid or disabled token", details="Please provide a valid access token"
        )
    if required_permission not in document["permissions"]:
        raise ApiProblem(
            403,
            "INSUFFICIENT_PERMISSIONS",
            "Insufficient permissions",
            details=f"Token requires '{required_permission}' permission",
        )
    return cast(MongoRef, document["owner"])
