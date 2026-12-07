"""Native role administration with existing grant and blocked-domain behavior."""

from datetime import datetime, timezone
from collections.abc import AsyncIterator
import json
from typing import Any, Callable, cast
from fastapi import APIRouter, Request, Depends
from starlette.exceptions import HTTPException
from starlette.responses import Response
from shrunk.api_errors import ApiProblem
from shrunk.api.dependencies import current_user, schema_json
from shrunk.client.roles import blocked_url_text
from shrunk.http import ClosingAsyncStreamingResponse, ContractRoute, LegacyJSONResponse, openapi_core_body
from shrunk.models.role import RoleEntity, RoleText, RoleEntities, RoleValidity, RoleGrant, PUT_ROLE_ENTITY_SCHEMA
from shrunk.util.string import domain_matches, validate_url, get_domain

router = APIRouter(prefix="/api/core/role", route_class=ContractRoute)


def require_role_manager(request: Request, role: str) -> None:
    if ("facstaff" if role == "whitelisted" else "admin") not in request.state.roles:
        raise HTTPException(403)


async def update_matching_links(db: Any, query: dict, matches: Callable[[str], bool], update: dict) -> None:
    cursor = db.urls.find(query, {"long_url": 1}).sort("_id", 1).batch_size(250).max_time_ms(30000)
    matched: list[dict[str, Any]] = []

    async def apply_batch() -> None:
        result = await db.urls.update_many({"$and": [query, {"$or": matched}]}, update)
        if result.matched_count != len(matched):
            raise ApiProblem(409, "BLOCKLIST_UPDATE_CONFLICT", "Links changed during the update. Please retry.")
        matched.clear()

    async with cursor:
        async for link in cursor:
            if matches(link.get("long_url", "")):
                matched.append({"_id": link["_id"], "long_url": link.get("long_url")})
            if len(matched) == 250:
                await apply_batch()
        if matched:
            await apply_batch()


@router.get("/{role_name}/text", name="role.get_role_text", response_model=RoleText)
async def get_role_text(request: Request, role_name: str, netid: str = Depends(current_user)) -> Response:
    require_role_manager(request, role_name)
    if role_name != "blocked_url":
        raise KeyError(role_name)
    return LegacyJSONResponse(RoleText(text=cast(dict[str, str | bool], blocked_url_text())))


@router.get("/{role_name}/entity", name="role.get_role_entities", response_model=RoleEntities)
async def get_role_entities(request: Request, role_name: str, netid: str = Depends(current_user)) -> Response:
    require_role_manager(request, role_name)
    query = {"role": role_name}
    if role_name == "whitelisted" and "admin" not in request.state.roles:
        query["granted_by"] = netid
    if request.method == "HEAD":
        return Response(content=b"", media_type="application/json")

    async def generate() -> AsyncIterator[str]:
        cursor = request.app.state.db.grants.find(query).batch_size(100).max_time_ms(30000)
        async with cursor:
            yield '{"entities":['
            first = True
            async for entity in cursor:
                if not first:
                    yield ","
                first = False
                row = RoleEntity(
                    entity=entity["entity"],
                    granted_by=entity["granted_by"],
                    comment=entity.get("comment"),
                    time_granted=entity["time_granted"].isoformat() if "time_granted" in entity else None,
                )
                yield json.dumps(row.model_dump(), sort_keys=True, separators=(",", ":"))
            yield "]}\n"

    return ClosingAsyncStreamingResponse(generate(), media_type="application/json")


@router.get("/{role_name}/validate_entity/{entity:b32}", name="role.validate_role_entity", response_model=RoleValidity)
async def validate_role_entity(
    request: Request, role_name: str, entity: str, netid: str = Depends(current_user)
) -> Response:
    if role_name != "whitelisted" or "admin" not in request.state.roles:
        require_role_manager(request, role_name)
    valid = (validate_url(entity) and bool(get_domain(entity))) if role_name == "blocked_url" else True
    data = RoleValidity(valid=valid)
    if not valid:
        data.reason = "That entity is not valid for this role."
    return LegacyJSONResponse(data.model_dump(exclude_unset=True))


@router.put(
    "/{role_name}/entity/{entity:b32}",
    name="role.put_role_entity",
    status_code=204,
    responses={409: {"description": "Links changed during the update; retry the request"}},
    openapi_extra=openapi_core_body(PUT_ROLE_ENTITY_SCHEMA),
)
async def put_role_entity(request: Request, role_name: str, entity: str) -> Response:
    data = await schema_json(request, RoleGrant, PUT_ROLE_ENTITY_SCHEMA)
    netid = await current_user(request)
    require_role_manager(request, role_name)
    if role_name != "blocked_url":
        from shrunk.client.exceptions import InvalidEntity

        raise InvalidEntity
    if not validate_url(entity) or not get_domain(entity):
        raise ApiProblem(400, "INVALID_BLOCKED_URL", "Enter a URL with a valid hostname.")
    db = request.app.state.db
    domain = get_domain(entity)
    if not await db.grants.find_one({"role": role_name, "entity": domain}):
        await db.grants.insert_one(
            {
                "role": role_name,
                "entity": domain,
                "granted_by": netid,
                "comment": data.comment,
                "time_granted": datetime.now(timezone.utc),
            }
        )
    await update_matching_links(
        db,
        {"deleted": {"$ne": True}},
        lambda url: domain_matches(url, domain),
        {"$set": {"deleted": True, "deleted_by": "!BLOCKED", "deleted_time": datetime.now(timezone.utc)}},
    )
    return Response("", status_code=204, media_type="text/html")


@router.delete(
    "/{role_name}/entity/{entity:b32}",
    name="role.delete_role_entity",
    status_code=204,
    responses={409: {"description": "Links changed during the update; retry the request"}},
)
async def delete_role_entity(
    request: Request, role_name: str, entity: str, netid: str = Depends(current_user)
) -> Response:
    require_role_manager(request, role_name)
    db = request.app.state.db
    if role_name == "blocked_url":
        domain = get_domain(entity)
        revoked_grant = await db.grants.find_one({"role": role_name, "entity": entity})
        remaining = db.grants.find({"role": role_name, "_id": {"$ne": revoked_grant["_id"] if revoked_grant else None}})
        remaining_domains = [grant["entity"] for grant in await remaining.to_list(length=None)]
        await update_matching_links(
            db,
            {"deleted": True, "deleted_by": "!BLOCKED"},
            lambda url: (
                domain_matches(url, domain) and not any(domain_matches(url, other) for other in remaining_domains)
            ),
            {"$set": {"deleted": False}, "$unset": {"deleted_by": 1, "deleted_time": 1}},
        )
    await db.grants.delete_one({"role": role_name, "entity": entity})
    return Response("", status_code=204, media_type="text/html")
