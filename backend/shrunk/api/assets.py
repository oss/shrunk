"""Serve the existing packaged backend assets."""

from pathlib import Path
from fastapi import APIRouter, Request, HTTPException
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response
from shrunk.http import ContractRoute
from shrunk.util.file_responses import asset_response

router = APIRouter(route_class=ContractRoute)
STATIC_DIRECTORY = Path(__file__).resolve().parents[1] / "static"


@router.get("/static/{filename:legacy_path}", name="static")
async def static_asset(request: Request, filename: str) -> Response:
    environ = {
        "REQUEST_METHOD": request.method,
        **{f"HTTP_{key.upper().replace('-', '_')}": value for key, value in request.headers.items()},
    }
    try:
        return await run_in_threadpool(asset_response, STATIC_DIRECTORY, filename, environ)
    except FileNotFoundError as error:
        raise HTTPException(404) from error
