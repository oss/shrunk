"""Native administrative analytics routes."""

from fastapi import APIRouter, Request
from starlette.exceptions import HTTPException
from starlette.responses import Response
from shrunk.api.dependencies import current_user, schema_json
from shrunk.client.aggregations import endpoint_stats_pipeline, admin_users_pipeline
from shrunk.http import ContractRoute, LegacyJSONResponse, openapi_core_body
from shrunk.models.admin import EndpointStatistics
from shrunk.models.admin import OverviewRequest, OverviewStatistics, OVERVIEW_STATS_SCHEMA
from datetime import datetime

router = APIRouter(prefix="/api/core/admin", route_class=ContractRoute)


@router.get("/stats/endpoint", name="admin.get_endpoint_stats", response_model=EndpointStatistics)
async def get_endpoint_stats(request: Request) -> Response:
    await current_user(request)
    if "admin" not in request.state.roles:
        raise HTTPException(403)
    rows = await (
        await request.app.state.db.endpoint_statistics.aggregate(endpoint_stats_pipeline, maxTimeMS=30000)
    ).to_list()
    rows.sort(key=lambda row: row["endpoint"])
    return LegacyJSONResponse(EndpointStatistics(stats=rows))


@router.post(
    "/stats/overview",
    name="admin.get_overview_stats",
    response_model=OverviewStatistics,
    openapi_extra=openapi_core_body(OVERVIEW_STATS_SCHEMA),
)
async def get_overview_stats(request: Request) -> Response:
    data = await schema_json(request, OverviewRequest, OVERVIEW_STATS_SCHEMA)
    await current_user(request)
    if "admin" not in request.state.roles:
        raise HTTPException(403)
    db = request.app.state.db
    if data.range is None:
        num_links = await db.urls.estimated_document_count(maxTimeMS=30000)
        num_visits = await db.visits.estimated_document_count(maxTimeMS=30000)
        num_users = await db.users.estimated_document_count(maxTimeMS=30000)
    else:
        users = await (await db.grants.aggregate(admin_users_pipeline, maxTimeMS=30000)).to_list(length=1)
        num_users = users[0]["count"] if users else 0
        begin, end = datetime.fromisoformat(data.range["begin"]), datetime.fromisoformat(data.range["end"])
        num_links = await db.urls.count_documents(
            {"$and": [{"timeCreated": {"$gte": begin}}, {"timeCreated": {"$lte": end}}]}, maxTimeMS=30000
        )
        num_visits = await db.visits.count_documents(
            {"$and": [{"time": {"$gte": begin}}, {"time": {"$lte": end}}]}, maxTimeMS=30000
        )
    return LegacyJSONResponse(OverviewStatistics(links=num_links, visits=num_visits, users=num_users))
