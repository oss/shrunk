"""Native browser link routes, migrated one operation at a time."""

from shrunk.http import registered_route_paths

from fastapi import APIRouter, Depends, Request
from bson import ObjectId
from bson.errors import InvalidId
from datetime import datetime
from typing import Any
from collections import OrderedDict
from collections.abc import AsyncIterator
from shrunk.client.orgs import org_summary_pipeline
from starlette.exceptions import HTTPException
from starlette.responses import Response
from shrunk.client.exceptions import (
    NoSuchObjectException,
    OrgOwnedLinkNotSupported,
    NotUserOrOrg,
    InvalidACL,
    BadAliasException,
    BadLongURLException,
    SecurityRiskDetected,
    LinkIsPendingOrRejected,
)
from shrunk.client.orgs_async import get_organization
from shrunk.api.dependencies import current_user, schema_json, valid_netid
from shrunk.api_errors import ApiProblem
from shrunk.client.exceptions import BulkLinkValidationError
from shrunk.client.links_async import modify_acl_bulk as modify_acl_bulk_documents
from shrunk.models.link import LinkBulkACL, MODIFY_BULK_ACL_SCHEMA
from shrunk.models.link import LinkBulkTransfer, TRANSFER_BULK_SCHEMA
from shrunk.client.links_async import transfer_bulk
from shrunk.client.links_async import delete_bulk_transactional
from shrunk.models.link import LinkBulkDelete, BULK_DELETE_SCHEMA
from shrunk.models.link import LinkVisitCounts
from shrunk.http import query_value
from shrunk.client.links_async import get_overall_visits
from shrunk.client.links_async import visits_query, visitor_id_for
from shrunk.models.link import LinkBrowserStats
from shrunk.models.link import LinkGeoIpStats
from shrunk.client.links_async import get_geoip_stats
from shrunk.client.links_async import get_daily_visits
from shrunk.models.link import LinkDailyVisits
from shrunk.util.stats import daily_visit_range
from shrunk.util.stats import anonymized_visit
from shrunk.http import ClosingAsyncStreamingResponse
from io import StringIO
import csv
from shrunk.util.stats import BrowserStats
from starlette.concurrency import run_in_threadpool
from shrunk.client.links_async import (
    long_url_is_blocked,
    alias_is_duplicate,
    alias_is_reserved,
    get_link_info,
    get_owner,
    may_edit,
    may_view,
    may_transfer,
    is_owner,
    delete_link as delete_link_document,
    clear_visits,
    remove_expiration_time,
    active_request_exists,
    cancel_request_edit_access,
    request_edit_access,
    modify_acl,
    create_link as create_link_document,
    modify_link as modify_link_document,
)
from shrunk.http import (
    ContractRoute,
    LegacyJSONResponse,
    openapi_core_body,
    openapi_json_body,
    openapi_query_parameters,
)
from shrunk.models.link import (
    LinkValidity,
    LinkDetails,
    LinkACLChange,
    MODIFY_ACL_SCHEMA,
    LinkCreate,
    LinkCreated,
    creation_schema,
    LinkPatch,
    MODIFY_LINK_SCHEMA,
)

router = APIRouter(prefix="/api/core/link", route_class=ContractRoute)


@router.get(
    "/{link_id:ObjectId}/stats",
    name="link.get_link_overall_stats",
    response_model=LinkVisitCounts,
    openapi_extra=openapi_query_parameters("source"),
)
async def get_link_overall_stats(request: Request, link_id: str) -> Response:
    netid = await current_user(request)
    identifier = ObjectId(link_id)
    if "admin" not in request.state.roles and not await may_view(request.app.state.db, identifier, netid):
        raise HTTPException(403)
    return LegacyJSONResponse(
        LinkVisitCounts(**await get_overall_visits(request.app.state.db, identifier, query_value(request, "source")))
    )


@router.get(
    "/{link_id:ObjectId}/stats/browser",
    name="link.get_link_browser_stats",
    response_model=LinkBrowserStats,
    openapi_extra=openapi_query_parameters("source"),
)
async def get_link_browser_stats(request: Request, link_id: str) -> Response:
    netid = await current_user(request)
    identifier = ObjectId(link_id)
    if "admin" not in request.state.roles and not await may_view(request.app.state.db, identifier, netid):
        raise HTTPException(403)
    db = request.app.state.db
    cursor = (
        db.visits.find(visits_query(identifier, query_value(request, "source")), {"user_agent": 1, "referer": 1})
        .batch_size(250)
        .max_time_ms(30000)
    )
    stats = BrowserStats()
    batch: list[dict[str, Any]] = []
    try:
        async for visit in cursor:
            batch.append(visit)
            if len(batch) == 250:
                await run_in_threadpool(stats.add, batch)
                batch.clear()
    finally:
        await cursor.close()
    if batch:
        await run_in_threadpool(stats.add, batch)
    return LegacyJSONResponse(LinkBrowserStats(**stats.result()))


@router.get(
    "/{link_id:ObjectId}/stats/geoip",
    name="link.get_link_geoip_stats",
    response_model=LinkGeoIpStats,
    openapi_extra=openapi_query_parameters("source"),
)
async def get_link_geoip_stats(request: Request, link_id: str) -> Response:
    netid = await current_user(request)
    identifier = ObjectId(link_id)
    if "admin" not in request.state.roles and not await may_view(request.app.state.db, identifier, netid):
        raise HTTPException(403)
    stats = await get_geoip_stats(request.app.state.db, identifier, query_value(request, "source"))
    return LegacyJSONResponse(LinkGeoIpStats(**stats))


@router.get(
    "/{link_id:ObjectId}/stats/visits",
    name="link.get_link_visit_stats",
    response_model=LinkDailyVisits,
    openapi_extra=openapi_query_parameters("source", "start_date", "end_date"),
)
async def get_link_visit_stats(request: Request, link_id: str) -> Response:
    netid = await current_user(request)
    identifier = ObjectId(link_id)
    if "admin" not in request.state.roles and not await may_view(request.app.state.db, identifier, netid):
        raise HTTPException(403)
    try:
        start, end = daily_visit_range(query_value(request, "start_date"), query_value(request, "end_date"))
    except (ValueError, OverflowError) as error:
        raise ApiProblem(400, "INVALID_DATE", "Provide valid ISO 8601 dates.") from error
    if start > end:
        raise ApiProblem(
            400,
            "INVALID_DATE_RANGE",
            "The start date must be before the end date.",
            fields={"start_date": "Choose a date before the end date."},
        )
    visits = await get_daily_visits(request.app.state.db, identifier, (start, end), query_value(request, "source"))
    return LegacyJSONResponse(LinkDailyVisits(visits=visits))


def safe_csv_cell(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    cleaned = "".join(" " if ord(char) < 32 or 127 <= ord(char) <= 159 else char for char in value)
    # A leading control character (after spaces) can hide a formula prefix from spreadsheet importers.
    leading = value.lstrip(" ")
    hidden_control = bool(leading) and (ord(leading[0]) < 32 or 127 <= ord(leading[0]) <= 159)
    return "'" + cleaned if hidden_control or cleaned.lstrip().startswith(("=", "+", "-", "@")) else cleaned


@router.get(
    "/{link_id:ObjectId}/visits",
    name="link.get_link_visits",
    response_class=Response,
    responses={200: {"description": "Visit CSV", "content": {"text/csv": {"schema": {"type": "string"}}}}},
)
async def get_link_visits(request: Request, link_id: str) -> Response:
    netid = await current_user(request)
    identifier = ObjectId(link_id)
    db = request.app.state.db
    if "admin" not in request.state.roles and not await may_view(db, identifier, netid):
        raise HTTPException(403)

    async def generate() -> AsyncIterator[str]:
        output = StringIO()
        writer = csv.writer(output)
        writer.writerow(
            [
                "link_id",
                "alias",
                "visitor_id",
                "mid",
                "uid",
                "user_agent",
                "referer",
                "state_code",
                "country_code",
                "time",
            ]
        )
        yield output.getvalue()
        output.seek(0)
        output.truncate(0)
        visitor_ids: OrderedDict[str, ObjectId] = OrderedDict()
        cursor = db.visits.find({"link_id": identifier}).batch_size(250).max_time_ms(30000)
        async with cursor:
            async for visit in cursor:
                row = anonymized_visit(visit, await visitor_id_for(db, str(visit["source_ip"]), visitor_ids))
                writer.writerow(
                    [
                        safe_csv_cell(value)
                        for value in [
                            row["link_id"],
                            row["alias"],
                            row["visitor_id"],
                            row.get("mid", ""),
                            row.get("uid", ""),
                            row["user_agent"],
                            row["referer"],
                            row["state_code"],
                            row["country_code"],
                            row["time"].isoformat(),
                        ]
                    ]
                )
                yield output.getvalue()
                output.seek(0)
                output.truncate(0)

    return ClosingAsyncStreamingResponse(
        () if request.method == "HEAD" else generate(),
        headers={"content-disposition": f"attachment; filename={link_id}.csv", "Content-Type": "text/csv"},
    )


@router.post(
    "/acl_bulk", name="link.modify_acl_bulk", status_code=204, openapi_extra=openapi_core_body(MODIFY_BULK_ACL_SCHEMA)
)
async def modify_acl_bulk(request: Request) -> Response:
    data = await schema_json(request, LinkBulkACL, MODIFY_BULK_ACL_SCHEMA)
    netid = await current_user(request)
    entry = dict(data.entry)
    try:
        if entry["type"] == "org":
            entry["_id"] = ObjectId(entry["_id"])
    except InvalidId as error:
        raise HTTPException(400) from error
    try:
        ids = [ObjectId(value) for value in data.link_ids]
    except InvalidId:
        return LegacyJSONResponse(
            {
                "errors": ["Unable to share one or more links."],
                "failed_ids": [value for value in data.link_ids if not ObjectId.is_valid(value)],
            },
            403,
        )
    try:
        await modify_acl_bulk_documents(
            request.app.state.db,
            ids,
            data.link_ids,
            netid,
            entry,
            data.action == "add",
            data.acl,
            request.app.state.settings,
            request.app.state.logger,
        )
    except BulkLinkValidationError as error:
        return LegacyJSONResponse(
            {"errors": ["Unable to share one or more links."], "failed_ids": error.failed_ids}, 403
        )
    except InvalidACL as error:
        raise ApiProblem(400, "INVALID_COLLABORATOR_REQUEST", "The collaborator request is invalid.") from error
    except NotUserOrOrg as error:
        raise ApiProblem(
            400, "INVALID_COLLABORATOR", "The selected collaborator is not a valid user or organization."
        ) from error
    return Response("", 204, media_type="text/html")


@router.post(
    "/transfer_bulk",
    name="link.transfer_links_bulk",
    status_code=204,
    openapi_extra=openapi_core_body(TRANSFER_BULK_SCHEMA),
)
async def transfer_links_bulk(request: Request) -> Response:
    data = await schema_json(request, LinkBulkTransfer, TRANSFER_BULK_SCHEMA)
    netid = await current_user(request)
    owner = data.owner.model_dump(by_alias=True)
    await validate_modification(request, netid, owner)
    if owner["type"] == "org":
        owner["_id"] = ObjectId(owner["_id"])
    try:
        ids = [ObjectId(value) for value in data.link_ids]
    except InvalidId:
        return LegacyJSONResponse(
            {
                "errors": ["Unable to transfer one or more links."],
                "failed_ids": [value for value in data.link_ids if not ObjectId.is_valid(value)],
            },
            403,
        )
    try:
        await transfer_bulk(request.app.state.db, ids, data.link_ids, netid, owner)
    except BulkLinkValidationError as error:
        return LegacyJSONResponse(
            {"errors": ["Unable to transfer one or more links."], "failed_ids": error.failed_ids}, 403
        )
    except NotUserOrOrg as error:
        raise ApiProblem(
            400,
            "INVALID_OWNER",
            "The selected owner is not a valid user or organization.",
            fields={"owner": "Select a valid user or organization."},
        ) from error
    return Response("", 204, media_type="text/html")


@router.post(
    "/delete_bulk", name="link.delete_links_bulk", status_code=204, openapi_extra=openapi_core_body(BULK_DELETE_SCHEMA)
)
async def delete_links_bulk(request: Request) -> Response:
    data = await schema_json(request, LinkBulkDelete, BULK_DELETE_SCHEMA)
    netid = await current_user(request)
    try:
        ids = [ObjectId(value) for value in data.link_ids]
    except InvalidId:
        return LegacyJSONResponse(
            {
                "errors": ["Unable to delete one or more links."],
                "failed_ids": [value for value in data.link_ids if not ObjectId.is_valid(value)],
            },
            403,
        )
    try:
        await delete_bulk_transactional(request.app.state.db, ids, data.link_ids, netid)
    except BulkLinkValidationError as error:
        return LegacyJSONResponse(
            {"errors": ["Unable to delete one or more links."], "failed_ids": error.failed_ids}, 403
        )
    return Response("", 204, media_type="text/html")


async def _browser_link_owner(
    request: Request, req: dict[str, Any], netid: str
) -> tuple[dict[str, Any], Response | None]:
    db = request.app.state.db
    owner: dict[str, Any] = {"_id": netid, "type": "netid"}
    if "guest" in request.state.roles:
        cursor = await db.organizations.aggregate([*org_summary_pipeline(netid, True), {"$limit": 1}], maxTimeMS=2000)
        async with cursor:
            orgs = await cursor.to_list(length=1)
        if not orgs:
            raise HTTPException(403)
        req["org_id"] = str(orgs[0]["id"])
    if "org_id" not in req:
        return owner, None
    try:
        identifier = ObjectId(req["org_id"])
    except InvalidId:
        return owner, Response("Invalid org id", status_code=400, media_type="text/html")
    owner = {"_id": identifier, "type": "org"}
    if await get_organization(db, identifier) is None:
        return owner, Response("No such org", status_code=400, media_type="text/html")
    if not await db.organizations.find_one({"_id": identifier, "members": {"$elemMatch": {"netid": netid}}}):
        return owner, Response("Not a member of the specified org", status_code=403, media_type="text/html")
    return owner, None


async def _create_browser_link(
    request: Request, req: dict[str, Any], owner: dict[str, Any], expiration: datetime | None
) -> tuple[Any, str]:
    try:
        return await create_link_document(
            request.app.state.db,
            req.get("title") or "Untitled Link",
            req["long_url"],
            req.get("alias"),
            expiration,
            owner,
            request.client.host if request.client else "",
            request.app.state.settings,
            request.app.state.logger,
            route_paths=registered_route_paths(request.app),
            domain=req["domain"],
            editors=req["editors"],
            viewers=req["viewers"],
            bypass_security_measures=req["bypass_security_measures"],
            is_tracking_pixel_link=req["is_tracking_pixel_link"],
            extension=req["tracking_pixel_extension"],
        )
    except BadLongURLException:
        raise ApiProblem(
            403,
            "INVALID_LONG_URL",
            "That destination URL is not allowed.",
            fields={"long_url": "Enter an allowed destination URL."},
        )
    except SecurityRiskDetected, LinkIsPendingOrRejected:
        raise ApiProblem(
            403,
            "SECURITY_RISK_DETECTED",
            "This link was identified as a potential security risk. Please contact an administrator if you believe this is incorrect.",
        )
    except NotUserOrOrg as error:
        raise ApiProblem(
            400,
            "INVALID_OWNER",
            "The selected owner is not a valid user or organization.",
            fields={"owner": "Select a valid user or organization."},
        ) from error
    except BadAliasException:
        raise ApiProblem(
            400, "INVALID_ALIAS", "That custom alias cannot be used.", fields={"alias": "Choose a different alias."}
        )


@router.post(
    "",
    name="link.create_link",
    response_model=LinkCreated,
    status_code=201,
    openapi_extra={
        **openapi_core_body(creation_schema(False)),
        "x-shrunk-testing-request-body": openapi_json_body(creation_schema(True))["requestBody"],
    },
)
async def create_link(request: Request) -> Response:
    data = await schema_json(request, LinkCreate, creation_schema(request.app.state.settings.testing))
    netid = await current_user(request)
    req = data.model_dump(exclude_unset=True)
    req.setdefault("editors", [])
    req.setdefault("viewers", [])
    req.setdefault("domain", "")
    req.setdefault("bypass_security_measures", False)
    req.setdefault("is_tracking_pixel_link", False)
    if req["is_tracking_pixel_link"]:
        req.setdefault("tracking_pixel_extension", ".png")
        req.setdefault("long_url", "http://example.com")
    else:
        req["tracking_pixel_extension"] = ""
    if "long_url" not in req:
        return Response("long_url is missing", status_code=400, media_type="text/html")
    if "admin" not in request.state.roles and req["bypass_security_measures"]:
        raise HTTPException(403)
    expiration = datetime.fromisoformat(req["expiration_time"].replace("Z", "")) if "expiration_time" in req else None
    owner, error = await _browser_link_owner(request, req, netid)
    if error is not None:
        return error
    if "alias" in req and not any(role in request.state.roles for role in ("admin", "power_user")):
        return Response("No permission to create a link with a custom alias", status_code=403, media_type="text/html")
    identifier, alias = await _create_browser_link(request, req, owner, expiration)
    return LegacyJSONResponse(LinkCreated(id=str(identifier), alias=alias), status_code=201)


@router.get("/validate_long_url/{long_url:b32}", name="link.validate_long_url", response_model=LinkValidity)
async def validate_long_url(request: Request, long_url: str, netid: str = Depends(current_user)) -> Response:
    valid = not await long_url_is_blocked(request.app.state.db, long_url)
    data = LinkValidity(valid=valid)
    if not valid:
        data.reason = "That long URL is not allowed."
    return LegacyJSONResponse(data.model_dump(exclude_none=True))


@router.get("/validate_duplicate_alias/{alias:b32}", name="link.validate_duplicate_alias", response_model=LinkValidity)
async def validate_duplicate_alias(request: Request, alias: str, netid: str = Depends(current_user)) -> Response:
    valid = not await alias_is_duplicate(request.app.state.db, alias, False)
    data = LinkValidity(valid=valid)
    if not valid:
        data.reason = "That alias already exists."
    return LegacyJSONResponse(data.model_dump(exclude_none=True))


@router.get("/validate_reserved_alias/{alias:b32}", name="link.validate_reserved_alias", response_model=LinkValidity)
async def validate_reserved_alias(request: Request, alias: str, netid: str = Depends(current_user)) -> Response:
    valid = not alias_is_reserved(alias, registered_route_paths(request.app))
    data = LinkValidity(valid=valid)
    if not valid:
        data.reason = "That alias cannot be used."
    return LegacyJSONResponse(data.model_dump(exclude_none=True))


@router.get(
    "/{link_id:ObjectId}",
    name="link.get_link",
    response_model=LinkDetails,
    openapi_extra={
        "x-legacy-methods": ["GET", "HEAD", "PATCH", "DELETE"],
        "x-legacy-allow": {"DELETE": ["GET", "HEAD", "PATCH"], "PATCH": ["GET", "HEAD"]},
    },
)
async def get_link(request: Request, link_id: str, netid: str = Depends(current_user)) -> Response:
    db = request.app.state.db
    identifier = ObjectId(link_id)
    try:
        info = await get_link_info(db, identifier)
    except NoSuchObjectException as error:
        raise HTTPException(404) from error
    is_admin = "admin" in request.state.roles
    if info.get("deleted", False) and not is_admin:
        raise HTTPException(404)
    if not is_admin and not await may_view(db, identifier, netid):
        raise HTTPException(403)

    async def enrich_acl(entries: list[dict]) -> list[dict]:
        result = []
        names = {}
        for entry in entries:
            enriched = dict(entry)
            value = entry.get("_id")
            if entry.get("type") == "org" and isinstance(value, (str, ObjectId)) and ObjectId.is_valid(value):
                key = str(value)
                if key not in names:
                    org = await get_organization(db, ObjectId(value))
                    names[key] = org["name"] if org is not None else None
                if names[key] is not None:
                    enriched["org_name"] = names[key]
            result.append(enriched)
        return result

    result = LinkDetails.model_validate(
        {
            "_id": info["_id"],
            "title": info["title"],
            "long_url": info["long_url"],
            "owner": await get_owner(db, identifier),
            "created_time": info["timeCreated"],
            "expiration_time": info.get("expiration_time"),
            "domain": info.get("domain"),
            "alias": info["alias"],
            "deleted": info.get("deleted", False),
            "deletion_info": {"deleted_by": info.get("deleted_by"), "delete_time": info.get("deleted_time")},
            "editors": await enrich_acl(info.get("editors", [])),
            "viewers": await enrich_acl(info.get("viewers", [])),
            "is_tracking_pixel_link": info.get("is_tracking_pixel_link", False),
            "may_edit": await may_edit(db, identifier, netid, is_admin),
            "may_transfer": await may_transfer(db, identifier, netid, is_admin),
        }
    )
    return LegacyJSONResponse(result)


async def validate_modification(request: Request, netid: str, owner: dict) -> None:
    db = request.app.state.db
    if owner["type"] == "netid":
        if not await valid_netid(request, owner["_id"]) or await db.users.find_one(
            {"netid": owner["_id"], "roles.role": "guest"}
        ):
            raise HTTPException(400)
        return
    try:
        identifier = ObjectId(owner["_id"])
    except InvalidId as error:
        raise HTTPException(400) from error
    if not await get_organization(db, identifier):
        raise HTTPException(400)
    if "admin" not in request.state.roles and not await db.organizations.find_one(
        {"_id": identifier, "members": {"$elemMatch": {"netid": netid}}}
    ):
        raise HTTPException(403)


@router.patch(
    "/{link_id:ObjectId}", name="link.modify_link", status_code=204, openapi_extra=openapi_core_body(MODIFY_LINK_SCHEMA)
)
async def modify_link(request: Request, link_id: str) -> Response:
    req = (await schema_json(request, LinkPatch, MODIFY_LINK_SCHEMA)).model_dump(exclude_unset=True, by_alias=True)
    netid = await current_user(request)
    if "expiration_time" in req and req["expiration_time"] is not None:
        req["expiration_time"] = datetime.fromisoformat(req["expiration_time"].replace("Z", ""))
    db, identifier = request.app.state.db, ObjectId(link_id)
    try:
        link = await get_link_info(db, identifier)
    except NoSuchObjectException as error:
        raise HTTPException(404) from error
    is_admin = "admin" in request.state.roles
    if not await may_edit(db, identifier, netid, is_admin) or (
        link.get("alias", "").startswith("who-") and not is_admin
    ):
        raise HTTPException(403)
    if "alias" in req:
        # Authorize before any alias lookup so unprivileged callers cannot probe which aliases exist.
        if not any(role in request.state.roles for role in ("admin", "power_user")):
            raise HTTPException(403)
        if await alias_is_duplicate(db, req["alias"], link.get("is_tracking_pixel_link", False)):
            raise ApiProblem(
                400,
                "ALIAS_TAKEN",
                "That alias already exists. Choose a different alias.",
                fields={"alias": "Choose a different alias."},
            )
        if alias_is_reserved(req["alias"], registered_route_paths(request.app)):
            raise ApiProblem(
                400,
                "ALIAS_RESERVED",
                "That alias is reserved and cannot be used.",
                fields={"alias": "Choose a different alias."},
            )
    if "owner" in req:
        if not await may_transfer(db, identifier, netid, is_admin):
            raise HTTPException(403)
        await validate_modification(request, netid, req["owner"])
    try:
        await modify_link_document(
            db,
            identifier,
            request.app.state.settings,
            request.app.state.logger,
            route_paths=registered_route_paths(request.app),
            title=req.get("title"),
            actor_netid=netid,
            long_url=req.get("long_url"),
            expiration_time=req.get("expiration_time"),
            clear_expiration="expiration_time" in req and req["expiration_time"] is None,
            owner=req.get("owner"),
            alias=req.get("alias"),
        )
    except BulkLinkValidationError as error:
        raise HTTPException(403) from error
    except NotUserOrOrg as error:
        raise HTTPException(400) from error
    except BadLongURLException:
        raise ApiProblem(
            400,
            "INVALID_LONG_URL",
            "That destination URL is not allowed.",
            fields={"long_url": "Enter an allowed destination URL."},
        )
    except BadAliasException:
        raise ApiProblem(
            400, "INVALID_ALIAS", "That custom alias cannot be used.", fields={"alias": "Choose a different alias."}
        )
    except SecurityRiskDetected, LinkIsPendingOrRejected:
        raise ApiProblem(
            403,
            "SECURITY_RISK_DETECTED",
            "This link was identified as a potential security risk. Please create a new link instead.",
        )
    return Response("", status_code=204, media_type="text/html")


@router.delete("/{link_id:ObjectId}", name="link.delete_link", status_code=204)
async def delete_link(request: Request, link_id: str, netid: str = Depends(current_user)) -> Response:
    identifier = ObjectId(link_id)
    db = request.app.state.db
    try:
        link = await get_link_info(db, identifier)
    except NoSuchObjectException as error:
        raise HTTPException(404) from error
    is_admin = "admin" in request.state.roles
    if not is_admin and not await is_owner(db, identifier, netid):
        raise HTTPException(403)
    if link.get("alias", "").startswith("who-") and not is_admin:
        raise HTTPException(403)
    await delete_link_document(db, identifier, netid)
    return Response("", status_code=204, media_type="text/html")


@router.post("/{link_id:ObjectId}/clear_visits", name="link.post_clear_visits", status_code=204)
async def post_clear_visits(request: Request, link_id: str, netid: str = Depends(current_user)) -> Response:
    identifier = ObjectId(link_id)
    db = request.app.state.db
    try:
        await get_link_info(db, identifier)
    except NoSuchObjectException as error:
        raise HTTPException(404) from error
    if "admin" not in request.state.roles and not await is_owner(db, identifier, netid):
        raise HTTPException(403)
    await clear_visits(db, identifier)
    return Response("", status_code=204, media_type="text/html")


@router.post("/{link_id:ObjectId}/revert", name="link.revert_link", status_code=204)
async def revert_link(request: Request, link_id: str, netid: str = Depends(current_user)) -> Response:
    identifier = ObjectId(link_id)
    db = request.app.state.db
    try:
        info = await get_link_info(db, identifier)
    except NoSuchObjectException as error:
        raise HTTPException(404) from error
    if not await may_edit(db, identifier, netid, "admin" in request.state.roles):
        raise HTTPException(403)
    if alias_is_reserved(info["alias"], registered_route_paths(request.app)) and await alias_is_duplicate(
        db,
        info["alias"],
        info.get("is_tracking_pixel_link", False),
    ):
        raise HTTPException(400)
    try:
        await remove_expiration_time(db, identifier)
    except NoSuchObjectException as error:
        raise HTTPException(404) from error
    return Response("", status_code=204, media_type="text/html")


@router.get("/{link_id:ObjectId}/active_request_exists", name="link.request_exists", response_model=bool)
async def request_exists(request: Request, link_id: str, netid: str = Depends(current_user)) -> bool:
    identifier = ObjectId(link_id)
    db = request.app.state.db
    try:
        await get_link_info(db, identifier)
    except NoSuchObjectException as error:
        raise HTTPException(404) from error
    if "admin" not in request.state.roles and not await may_view(db, identifier, netid):
        raise HTTPException(403)
    return await active_request_exists(db, identifier, netid)


@router.post("/{link_id:ObjectId}/cancel_request_edit_access", name="link.cancel_request_edit", status_code=204)
async def cancel_request_edit(request: Request, link_id: str, netid: str = Depends(current_user)) -> Response:
    identifier = ObjectId(link_id)
    db = request.app.state.db
    try:
        await get_link_info(db, identifier)
    except NoSuchObjectException as error:
        raise HTTPException(404) from error
    if "admin" not in request.state.roles and not await may_view(db, identifier, netid):
        raise HTTPException(403)
    await cancel_request_edit_access(db, identifier, netid)
    return Response("", status_code=204, media_type="text/html")


@router.post("/{link_id:ObjectId}/request_edit_access", name="link.post_request_edit", status_code=204)
async def post_request_edit(request: Request, link_id: str, netid: str = Depends(current_user)) -> Response:
    identifier = ObjectId(link_id)
    db = request.app.state.db
    try:
        await get_link_info(db, identifier)
    except NoSuchObjectException as error:
        raise HTTPException(404) from error
    if "admin" not in request.state.roles and not await may_view(db, identifier, netid):
        raise HTTPException(403)
    try:
        await request_edit_access(
            db,
            request.app.state.mail,
            identifier,
            netid,
            request.app.state.settings,
            request.app.state.logger,
            request.app.state.settings.public_origin + "/",
        )
    except OrgOwnedLinkNotSupported:
        return LegacyJSONResponse(
            {"message": "Requesting edit access is not supported for links owned by an organization"}, status_code=400
        )
    return Response("", status_code=204, media_type="text/html")


@router.patch(
    "/{link_id:ObjectId}/acl",
    name="link.modify_acl",
    status_code=204,
    openapi_extra=openapi_core_body(MODIFY_ACL_SCHEMA),
)
async def modify_link_acl(request: Request, link_id: str) -> Response:
    data = await schema_json(request, LinkACLChange, MODIFY_ACL_SCHEMA)
    netid = await current_user(request)
    identifier = ObjectId(link_id)
    db = request.app.state.db
    try:
        await get_link_info(db, identifier)
    except NoSuchObjectException as error:
        raise HTTPException(404) from error
    if not await may_edit(db, identifier, netid, "admin" in request.state.roles):
        raise HTTPException(403)
    entry = dict(data.entry)
    if entry["type"] == "org":
        try:
            entry["_id"] = ObjectId(entry["_id"])
        except InvalidId as error:
            raise ApiProblem(
                400,
                "INVALID_ORGANIZATION",
                "Select a valid organization.",
                fields={"entry._id": "Select a valid organization."},
            ) from error
    try:
        await modify_acl(
            db, identifier, entry, data.action == "add", data.acl, request.app.state.settings, request.app.state.logger
        )
    except InvalidACL as error:
        raise ApiProblem(400, "INVALID_COLLABORATOR_REQUEST", "The collaborator request is invalid.") from error
    except NotUserOrOrg as error:
        raise ApiProblem(
            400, "INVALID_COLLABORATOR", "The selected collaborator is not a valid user or organization."
        ) from error
    return Response("", status_code=204, media_type="text/html")
