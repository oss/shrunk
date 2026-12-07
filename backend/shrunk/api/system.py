"""Operational FastAPI routes."""

from importlib.metadata import version, PackageNotFoundError
import asyncio
import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from pymongo.errors import PyMongoError
from starlette.responses import Response

from shrunk.http import ContractRoute, LegacyJSONResponse
from shrunk.models.system import EmptyResult, FeatureFlags, Version

router = APIRouter(prefix="/api/core", route_class=ContractRoute)
DATA_DIR = Path(__file__).resolve().parents[1] / "static/data"
READINESS_TIMEOUT_SECONDS = 2.0


@router.api_route("/health", methods=["GET", "HEAD"], name="health.health", response_model=EmptyResult)
async def health() -> LegacyJSONResponse:
    return LegacyJSONResponse({})


@router.api_route(
    "/ready",
    methods=["GET", "HEAD"],
    name="health.ready",
    response_model=EmptyResult,
    responses={503: {"description": "Database unavailable", "model": EmptyResult}},
)
async def ready(request: Request) -> LegacyJSONResponse:
    try:
        async with asyncio.timeout(READINESS_TIMEOUT_SECONDS):
            topology = await request.app.state.db.command("hello")
            if not (
                topology.get("logicalSessionTimeoutMinutes") is not None
                and topology.get("isWritablePrimary")
                and (topology.get("setName") or topology.get("msg") == "isdbgrid")
            ):
                return LegacyJSONResponse({}, status_code=503)
    except PyMongoError, TimeoutError:
        return LegacyJSONResponse({}, status_code=503)
    return LegacyJSONResponse({})


@router.api_route("/enabled", methods=["GET", "HEAD"], name="get_features_flag", response_model=FeatureFlags)
async def enabled(request: Request) -> FeatureFlags:
    return FeatureFlags(**request.app.state.settings.feature_flags())


@router.api_route("/admin/app-version", methods=["GET", "HEAD"], name="admin._shrunk_version", response_model=Version)
async def app_version() -> Version:
    try:
        value = version("shrunk")
    except PackageNotFoundError:
        value = "DEV_BUILD"
    return Version(version=value)


@router.api_route(
    "/motd",
    methods=["GET", "HEAD"],
    name="motd.get_motd",
    response_class=Response,
    responses={200: {"description": "Message of the day", "content": {"text/html": {"schema": {"type": "string"}}}}},
)
async def motd(request: Request) -> Response:
    value = request.app.state.settings.motd
    return Response(value or "", status_code=404 if value is None else 200, media_type="text/html")


def release_notes() -> list:
    releases: list = json.loads((DATA_DIR / "release_notes.json").read_text(encoding="utf-8"))
    contributors = json.loads((DATA_DIR / "contributors.json").read_text(encoding="utf-8"))
    for release in releases:
        for changes in release["categories"].values():
            for change in changes:
                change["contributors"] = [contributors.get(key, key) for key in change["contributors"]]
                if change.get("product", "website") not in {"website", "ms-office", "public-api"}:
                    raise ValueError("Invalid product")
    return releases


@router.api_route(
    "/release-notes", methods=["GET", "HEAD"], name="serve_release_notes", response_model=list[dict[str, Any]]
)
def get_release_notes() -> LegacyJSONResponse:
    # File I/O runs in Starlette's worker thread, not on the event loop.
    return LegacyJSONResponse(release_notes())
