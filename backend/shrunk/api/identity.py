"""Native identity routes, migrated one complete operation at a time."""

from datetime import datetime, timezone
from collections.abc import AsyncIterator
import json

from fastapi import APIRouter, Request, Depends
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.concurrency import run_in_threadpool
from pymongo.asynchronous.client_session import AsyncClientSession
from shrunk.util.ldap import query_position_info

from shrunk.api.dependencies import current_user, require_admin, user_json, valid_netid
from shrunk.client.users_async import initialize_user
from shrunk.api_errors import ApiProblem
from shrunk.client.exceptions import GuestMembershipConflict, InvalidEntity
from shrunk.client.orgs_async import grant_guest_role

from shrunk.client.users import (
    get_user_system_options as user_system_options,
    user_summary_pipeline,
    user_list_pipeline,
    USER_ROLES,
    user_document,
    format_position_info,
)
from shrunk.http import ClosingAsyncStreamingResponse, ContractRoute, LegacyJSONResponse, openapi_core_body
from shrunk.models.user import (
    UserInfo,
    UserCreate,
    UserDelete,
    UserRoleChange,
    UserFilters,
    UserList,
    UserListResponse,
    UserOptions,
    UserValidity,
    PositionInfo,
    UserSummary,
)

router = APIRouter(prefix="/api/core/user", route_class=ContractRoute)


@router.get("/info", name="user.get_user_info", response_model=UserInfo, response_model_exclude_unset=True)
async def get_user_info(request: Request) -> UserInfo:
    if "user" not in request.session:
        return UserInfo(netid="", privileges=[])
    netid = request.session["user"].get("netid", "")
    cursor = await request.app.state.db.users.aggregate(user_summary_pipeline(netid))
    users = await cursor.to_list(length=1)
    return UserInfo(
        netid=netid,
        privileges=users[0].get("roles", []) if users else [],
        motd=request.app.state.settings.motd,
    )


@router.post(
    "",
    name="user.create_user",
    status_code=204,
    openapi_extra={
        "x-legacy-methods": ["POST", "DELETE"],
        **openapi_core_body(UserCreate.model_json_schema(), unsupported_media=True),
    },
)
async def create_user(request: Request, netid: str = Depends(current_user)) -> Response:
    require_admin(request)
    data = await user_json(request, UserCreate)
    if not data.netid or not await valid_netid(request, data.netid):
        raise HTTPException(400)
    if await request.app.state.db.users.find_one({"netid": data.netid}):
        raise HTTPException(400)
    try:
        await initialize_user(request.app.state.db, data.netid, data.roles, netid)
    except InvalidEntity as error:
        raise HTTPException(400) from error
    return Response("", status_code=204, media_type="text/html")


@router.delete(
    "",
    name="user.delete_user",
    status_code=204,
    openapi_extra=openapi_core_body(UserDelete.model_json_schema(), unsupported_media=True),
)
async def delete_user(request: Request, netid: str = Depends(current_user)) -> Response:
    require_admin(request)
    data = await user_json(request, UserDelete)
    if not data.netid:
        raise HTTPException(400)
    db = request.app.state.db

    async def delete_account(session: AsyncClientSession) -> None:
        result = await db.users.delete_one({"netid": data.netid}, session=session)
        if not result.deleted_count:
            raise HTTPException(404)
        await db.browser_sessions.delete_many({"netid": data.netid}, session=session)

    async with db.client.start_session() as session:
        await session.with_transaction(delete_account)
    return Response("", status_code=204, media_type="text/html")


_PROBLEM = {"application/json": {"schema": {"type": "object", "required": ["error"]}}}


@router.patch(
    "/roles",
    name="user.add_user_role",
    status_code=204,
    responses={409: {"description": "A guest-only user can belong to one organization", "content": _PROBLEM}},
    openapi_extra={
        "x-legacy-methods": ["PATCH", "DELETE", "GET", "HEAD"],
        **openapi_core_body(UserRoleChange.model_json_schema(), unsupported_media=True),
    },
)
async def add_user_role(request: Request, netid: str = Depends(current_user)) -> Response:
    require_admin(request)
    data = await user_json(request, UserRoleChange)
    if not data.netid or not data.role or not await valid_netid(request, data.netid):
        raise HTTPException(400)
    if data.role not in USER_ROLES:
        raise HTTPException(403)
    db = request.app.state.db
    target = await db.users.find_one({"netid": data.netid})
    if not target:
        raise HTTPException(400)
    already_granted = data.role in [role.get("role") for role in target.get("roles", [])]
    if already_granted and data.role != "blacklisted":
        raise HTTPException(403)
    role = user_document(data.netid, data.role, netid)["roles"][0]
    role["comment"] = data.comment if data.comment is not None else ""
    if data.role == "blacklisted":
        if not already_granted:

            async def blacklist_user(session: AsyncClientSession) -> None:
                await db.users.update_one({"netid": data.netid}, {"$push": {"roles": role}}, session=session)
                await db.browser_sessions.delete_many({"netid": data.netid}, session=session)

            async with db.client.start_session() as session:
                await session.with_transaction(blacklist_user)
        await db.urls.update_many(
            {"owner._id": data.netid, "owner.type": "netid", "deleted": {"$ne": True}},
            {"$set": {"deleted": True, "deleted_by": "!BLACKLISTED", "deleted_time": datetime.now(timezone.utc)}},
        )
    elif data.role == "guest":
        try:
            await grant_guest_role(db, data.netid, role)
        except GuestMembershipConflict as error:
            raise ApiProblem(
                409, "GUEST_MEMBERSHIP_CONFLICT", "This user belongs to more than one organization."
            ) from error
    else:
        await db.users.update_one({"netid": data.netid}, {"$push": {"roles": role}})
    return Response("", status_code=204, media_type="text/html")


@router.delete(
    "/roles",
    name="user.remove_user_role",
    status_code=204,
    openapi_extra=openapi_core_body(UserRoleChange.model_json_schema(), unsupported_media=True),
)
async def remove_user_role(request: Request, netid: str = Depends(current_user)) -> Response:
    require_admin(request)
    data = await user_json(request, UserRoleChange)
    if not data.netid or not data.role:
        raise HTTPException(400)
    if data.role not in USER_ROLES:
        raise HTTPException(403)
    db = request.app.state.db
    target = await db.users.find_one({"netid": data.netid})
    if not target:
        raise HTTPException(404)
    if data.role not in [role.get("role") for role in target.get("roles", [])]:
        raise HTTPException(403)
    if data.role == "guest":

        async def revoke_guest(session: AsyncClientSession) -> None:
            await db.users.update_one({"netid": data.netid}, {"$pull": {"roles": {"role": "guest"}}}, session=session)
            await db.browser_sessions.delete_many({"netid": data.netid, "guest_only": True}, session=session)

        async with db.client.start_session() as session:
            await session.with_transaction(revoke_guest)
    else:
        await db.users.update_one({"netid": data.netid}, {"$pull": {"roles": {"role": data.role}}})
    if data.role == "blacklisted":
        await db.urls.update_many(
            {"owner._id": data.netid, "owner.type": "netid", "deleted": True, "deleted_by": "!BLACKLISTED"},
            {"$set": {"deleted": False}, "$unset": {"deleted_by": 1, "deleted_time": 1}},
        )
    return Response("", status_code=204, media_type="text/html")


@router.post(
    "/all",
    name="user.get_all_users",
    response_model=UserListResponse,
    openapi_extra={
        "x-legacy-methods": ["POST", "GET", "HEAD"],
        **openapi_core_body(UserFilters.model_json_schema(), unsupported_media=True),
    },
)
async def get_all_users(request: Request, netid: str = Depends(current_user)) -> Response:
    require_admin(request)
    data = await user_json(request, UserFilters)
    try:
        pipeline = user_list_pipeline([operation.model_dump(exclude_unset=True) for operation in data.operations])
    except (ValueError, TypeError) as error:
        raise HTTPException(400) from error

    async def generate() -> AsyncIterator[str]:
        cursor = await request.app.state.db.users.aggregate(pipeline, batchSize=100, maxTimeMS=30000)
        async with cursor:
            yield '{"users":['
            first = True
            async for user in cursor:
                if not first:
                    yield ","
                first = False
                yield json.dumps(UserList.model_validate(user).model_dump(), sort_keys=True, separators=(",", ":"))
            yield "]}\n"

    return ClosingAsyncStreamingResponse(generate(), media_type="application/json")


@router.get(
    "/options",
    name="user.get_user_system_options",
    response_model=UserOptions,
    openapi_extra={"security": [{"SessionCookie": []}]},
)
async def get_user_system_options(request: Request, netid: str = Depends(current_user)) -> Response:
    require_admin(request)
    return LegacyJSONResponse(UserOptions(options=user_system_options()))


@router.get(
    "/{entity:b32}/valid",
    name="user.is_valid_entity",
    response_model=UserValidity,
    openapi_extra={"security": [{"SessionCookie": []}]},
)
async def is_valid_entity(request: Request, entity: str, netid: str = Depends(current_user)) -> Response:
    return LegacyJSONResponse(UserValidity(valid=await valid_netid(request, entity)))


@router.get(
    "/{entity:b32}/position",
    name="user.get_position_info",
    response_model=PositionInfo,
    openapi_extra={"security": [{"SessionCookie": []}]},
)
async def get_position_info(request: Request, entity: str, netid: str = Depends(current_user)) -> Response:
    require_admin(request)
    info = await run_in_threadpool(
        query_position_info, entity, settings=request.app.state.settings, logger=request.app.state.logger
    )
    return LegacyJSONResponse(PositionInfo(**format_position_info(info)))


@router.get(
    "/{user}", name="user.get_user", response_model=UserSummary, openapi_extra={"security": [{"SessionCookie": []}]}
)
async def get_user(request: Request, user: str, netid: str = Depends(current_user)) -> Response:
    require_admin(request)
    if not await valid_netid(request, user):
        raise HTTPException(400)
    cursor = await request.app.state.db.users.aggregate(user_summary_pipeline(user))
    users = await cursor.to_list(length=1)
    if not users:
        raise HTTPException(404)
    return LegacyJSONResponse(UserSummary(**users[0]))
