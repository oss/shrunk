"""File responses retain Werkzeug's established conditional and range behavior."""

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any
from starlette.concurrency import iterate_in_threadpool, run_in_threadpool
from starlette.responses import Response, StreamingResponse
from starlette.types import Receive, Scope, Send
from werkzeug.exceptions import RequestedRangeNotSatisfiable
from werkzeug.utils import send_file
from shrunk.util.assets import asset_path
from shrunk.util.github import asset_publication_lock, published_assets


def outlook_asset_response(root: Path, env: str, filename: str, environ: dict[str, Any]) -> Response:
    with asset_publication_lock(root, shared=True):
        return asset_response(published_assets(root) / env, filename, environ)


class ClosingStreamingResponse(StreamingResponse):
    def __init__(self, *args: Any, close: Callable[[], None], **kwargs: Any) -> None:
        self._close = close
        super().__init__(*args, **kwargs)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await run_in_threadpool(self._close)


def asset_response(directory: Path, filename: str, environ: dict[str, Any]) -> Response:
    try:
        legacy = send_file(asset_path(directory, filename), environ)
    except RequestedRangeNotSatisfiable as error:
        headers = dict(error.get_headers())
        headers["Accept-Ranges"] = "bytes"
        headers["Cache-Control"] = "no-cache"
        return Response(error.get_body(), status_code=error.code, headers=headers)
    try:
        body: Iterable[bytes] = legacy.get_app_iter(environ)
        close_body = getattr(body, "close", None)

        def close() -> None:
            try:
                if close_body:
                    close_body()
            finally:
                legacy.close()

        headers = dict(legacy.get_wsgi_headers(environ))
        headers.setdefault("Accept-Ranges", "bytes")
        return ClosingStreamingResponse(
            iterate_in_threadpool(body),
            status_code=legacy.status_code,
            headers=headers,
            close=close,
        )
    except BaseException:
        legacy.close()
        raise
