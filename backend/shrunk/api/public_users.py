"""Native public user operations with existing token and query contracts."""

import json
from contextlib import aclosing
from collections.abc import AsyncIterator
from fastapi import APIRouter, Request
from starlette.responses import Response
from shrunk.http import ClosingAsyncStreamingResponse
from shrunk.api.dependencies import current_token
from shrunk.api_errors import ApiProblem
from shrunk.client.users_async import valid_netid
from shrunk.client.users import user_list_pipeline
from shrunk.client.links_async import iter_public_user_links, public_user_links_query
from shrunk.models.public_link import PublicLink, PublicLinks
from shrunk.http import ContractRoute, json_default, query_value
from shrunk.models.public_user import PublicUserQuery, PublicUsers

router = APIRouter(prefix="/api/v1/users", route_class=ContractRoute)


@router.get(
    "",
    name="userv1.get_all_users",
    response_model=PublicUsers,
    openapi_extra={
        "parameters": [
            {
                "name": "roles",
                "in": "query",
                "required": False,
                "schema": {"type": "string"},
                "description": "Comma-separated roles: admin, facstaff, power_user, or whitelisted.",
            },
            {
                "name": "filter",
                "in": "query",
                "required": False,
                "schema": {"type": "string"},
                "description": "Comma-separated fields: netid, organizations, roles, or linksCreated.",
            },
        ]
    },
)
async def get_all_users(request: Request) -> Response:
    owner = await current_token(request, "read:users")
    if owner["type"] != "netid":
        raise ApiProblem(
            403,
            "INSUFFICIENT_PERMISSIONS",
            "You do not have permission to view users",
            details="This operation requires a Super Token",
        )
    allowed = {"roles", "filter"}
    valid_roles = {"admin", "facstaff", "power_user", "whitelisted"}
    valid_fields = {"netid", "organizations", "roles", "linksCreated"}
    for param in request.query_params.keys():
        if param not in allowed:
            raise ApiProblem(
                400,
                "INVALID_QUERY_PARAMETER",
                "Invalid query parameter",
                details=f"Parameter '{param}' is not allowed. Valid parameters: {', '.join(sorted(allowed))}",
            )
    data = PublicUserQuery(roles=query_value(request, "roles"), filter=query_value(request, "filter"))
    operations = []
    if data.roles == "":
        raise ApiProblem(
            400,
            "EMPTY_ROLES_PARAMETER",
            "Empty roles parameter",
            details="The 'roles' parameter cannot be empty. Provide a valid role or omit the parameter.",
        )
    if data.roles:
        roles = [role.strip() for role in data.roles.split(",")]
        for role in roles:
            if role not in valid_roles:
                raise ApiProblem(
                    400,
                    "INVALID_ROLE",
                    "Invalid role",
                    details=f"Role '{role}' is not valid. Valid roles: {', '.join(sorted(valid_roles))}",
                )
        operations.append(
            {"field": "roles", "filterString": ",".join(roles), "specification": "contains", "type": "filter"}
        )
    if data.filter == "":
        raise ApiProblem(
            400,
            "EMPTY_FILTER_PARAMETER",
            "Empty filter parameter",
            details="The 'filter' parameter cannot be empty. Provide valid fields or omit the parameter.",
        )
    fields = ["netid", "roles", "linksCreated", "organizations"]
    if data.filter:
        fields = [field.strip() for field in data.filter.split(",")]
        for field in fields:
            if field not in valid_fields:
                raise ApiProblem(
                    400,
                    "INVALID_FIELD",
                    "Invalid field",
                    details=f"Field '{field}' is not valid. Valid fields: {', '.join(sorted(valid_fields))}",
                )
    if request.method == "HEAD":
        return Response(content=b"", media_type="application/json")

    async def generate() -> AsyncIterator[str]:
        cursor = await request.app.state.db.users.aggregate(
            user_list_pipeline(operations), batchSize=100, maxTimeMS=30000
        )
        try:
            yield '{"users":['
            first = True
            async for row in cursor:
                if not first:
                    yield ","
                first = False
                user = {field: row[field] for field in fields if field in row}
                yield json.dumps(user, default=json_default, sort_keys=True, separators=(",", ":"))
            yield "]}\n"
        finally:
            await cursor.close()

    return ClosingAsyncStreamingResponse(generate(), media_type="application/json")


@router.get(
    "/{netid}/links",
    name="userv1.get_user_accessible_links",
    response_model=PublicLinks,
    responses={404: {"description": "Link owner not found"}},
)
async def get_user_accessible_links(request: Request, netid: str) -> Response:
    owner = await current_token(request, "read:links")
    if owner["type"] != "netid":
        raise ApiProblem(
            403,
            "INSUFFICIENT_PERMISSIONS",
            "You do not have permission to view this user's links",
            details="This operation requires a Super Token",
        )
    if not await valid_netid(request.app.state.db, netid, request.app.state.settings, request.app.state.logger):
        raise ApiProblem(400, "INVALID_NETID", "Invalid netid", details="The provided netid does not exist")
    db = request.app.state.db
    query = await public_user_links_query(db, netid)
    missing_owners = await db.urls.aggregate(
        [
            {"$match": query},
            {"$match": {"owner.type": "org"}},
            {
                "$set": {
                    "_owner_id": {
                        "$convert": {"input": "$owner._id", "to": "objectId", "onError": None, "onNull": None}
                    }
                }
            },
            {"$lookup": {"from": "organizations", "localField": "_owner_id", "foreignField": "_id", "as": "_owner"}},
            {"$match": {"_owner": {"$size": 0}}},
            {"$limit": 1},
        ],
        maxTimeMS=30000,
    )
    async with missing_owners:
        missing = await missing_owners.to_list(length=1)
    if missing:
        raise ApiProblem(
            404, "NO_SUCH_OBJECT", "Link not found", details="This link does not exist or the id is invalid."
        )
    if request.method == "HEAD":
        return Response(content=b"", media_type="application/json")

    async def generate() -> AsyncIterator[str]:
        yield '{"links":['
        first = True
        async with aclosing(iter_public_user_links(db, query)) as links:
            async for link in links:
                if not first:
                    yield ","
                first = False
                data = PublicLink.model_validate(link).model_dump(by_alias=True)
                yield json.dumps(data, default=json_default, sort_keys=True, separators=(",", ":"))
        yield "]}\n"

    return ClosingAsyncStreamingResponse(generate(), media_type="application/json")
