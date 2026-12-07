"""Static file streams retain their cleanup when the client disconnects."""

import asyncio

from starlette.requests import ClientDisconnect
from starlette.responses import StreamingResponse
import pytest
from werkzeug.wrappers import Response as WerkzeugResponse

from shrunk.util import file_responses


def test_asset_response_streams_and_closes_on_disconnect(tmp_path, monkeypatch):
    class Body:
        closed = False

        def __iter__(self):
            return self

        def __next__(self):
            return b"asset bytes"

        def close(self):
            self.closed = True

    body = Body()
    legacy = WerkzeugResponse(body, direct_passthrough=True)
    path = tmp_path / "asset.js"
    path.write_bytes(b"asset bytes")
    monkeypatch.setattr(file_responses, "send_file", lambda *_args: legacy)

    response = file_responses.asset_response(tmp_path, "asset.js", {"REQUEST_METHOD": "GET"})
    assert isinstance(response, StreamingResponse)
    assert response.headers["accept-ranges"] == "bytes"
    assert not hasattr(response, "body")

    async def send(message):
        if message["type"] == "http.response.body" and message["body"]:
            raise OSError("client disconnected")

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    with pytest.raises(ClientDisconnect):
        asyncio.run(
            response(
                {"type": "http", "method": "GET", "asgi": {"spec_version": "2.4"}},
                receive,
                send,
            )
        )
    assert body.closed


def test_asset_response_marks_unsatisfiable_ranges(tmp_path):
    path = tmp_path / "asset.js"
    path.write_bytes(b"asset bytes")

    response = file_responses.asset_response(
        tmp_path,
        "asset.js",
        {"REQUEST_METHOD": "GET", "HTTP_RANGE": "bytes=999-"},
    )

    assert response.status_code == 416
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["content-range"] == "bytes */11"
    assert response.headers["cache-control"] == "no-cache"
