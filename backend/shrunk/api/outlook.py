"""Outlook HTTP adapters; existing integration helpers perform update work."""

import json
from fastapi import APIRouter, Request, HTTPException
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response
from shrunk.http import ContractRoute
from shrunk.models.outlook import OutlookEvent
from shrunk.util.github import pull_outlook_assets_from_github
from shrunk.util.verification import verify_signature
from shrunk.util.file_responses import outlook_asset_response

router = APIRouter(route_class=ContractRoute)


@router.post("/outlook/update", name="_outlook_webhook")
async def outlook_webhook(request: Request) -> Response:
    settings = request.app.state.settings
    logger = request.app.state.logger
    try:
        body = await request.body()
        verify_signature(
            body,
            settings.outlook_webhook_secret.get_secret_value(),
            request.headers.get("X-Hub-Signature-256"),
            logger=logger,
        )
        event = OutlookEvent.model_validate(json.loads(body))
    except ValueError:
        logger.warning("Unable to verify Outlook webhook")
        return Response("Unauthorized", 401, media_type="text/html")
    if request.headers.get("X-GitHub-Event") == "create" and event.ref_type == "tag":
        try:
            await run_in_threadpool(pull_outlook_assets_from_github, settings, logger=logger)
        except Exception:  # pylint: disable=broad-exception-caught
            logger.exception("Unable to update Outlook assets")
            return Response("Unable to update Outlook assets", 503, media_type="text/html")
    return Response("OK", media_type="text/html")


@router.get("/outlook/assets/{env}/{filename:legacy_path}", name="_outlook_assets_prod")
async def outlook_assets(request: Request, env: str, filename: str) -> Response:
    if env not in {"dev", "prod"}:
        return Response("Bad Request. Env variable was invalid.", 400, media_type="text/html")
    environ = {
        "REQUEST_METHOD": request.method,
        **{f"HTTP_{key.upper().replace('-', '_')}": value for key, value in request.headers.items()},
    }
    try:
        return await run_in_threadpool(
            outlook_asset_response, request.app.state.settings.outlook_assets_dir, env, filename, environ
        )
    except FileNotFoundError as error:
        raise HTTPException(404) from error
