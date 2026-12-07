"""Limits apply before routing, including bodies delivered in several chunks."""

import asyncio
from shrunk.app import RequestSizeLimit


def test_chunked_body_limit_and_replay():
    async def exercise(chunks, limit):
        messages = [
            {"type": "http.request", "body": chunk, "more_body": i < len(chunks) - 1} for i, chunk in enumerate(chunks)
        ]
        sent, received = [], []

        async def receive():
            return messages.pop(0)

        async def send(message):
            sent.append(message)

        async def app(_scope, receive, send):
            received.append(await receive())
            await send({"type": "http.response.start", "status": 200, "headers": []})

        await RequestSizeLimit(app, limit)(
            {"type": "http", "method": "POST", "path": "/api/core/test", "headers": []}, receive, send
        )
        return sent, received

    sent, received = asyncio.run(exercise([b"ab", b"cd"], 4))
    assert sent[0]["status"] == 200
    assert received[0]["body"] == b"abcd"
    sent, received = asyncio.run(exercise([b"ab", b"cde"], 4))
    assert sent[0]["status"] == 413
    assert not received


def test_oversized_requests_are_rate_limited_and_receive_request_headers(db, monkeypatch):
    from fastapi.testclient import TestClient
    from shrunk.app import create_app

    import shrunk.app as application

    monkeypatch.setattr(application, "MAX_REQUEST_BYTES", 32)
    monkeypatch.setattr(application, "IP_REQUESTS_PER_MINUTE", 1)
    settings = db.settings.model_copy(update={"rate_limit_multiplier": 1})
    with TestClient(create_app(settings), client=("192.0.2.10", 1234)) as client:
        response = client.post("/api/core/user", content=b"x" * 33, headers={"X-Request-ID": "large-body-test"})
        assert response.status_code == 413
        assert response.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
        assert response.headers["X-Request-ID"] == "large-body-test"
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert client.post("/api/core/user", content=b"x" * 33).status_code == 429


def test_declared_oversize_rejected_before_reading_and_disconnect_stops_processing():
    async def exercise(headers, messages):
        sent, read, routed = [], [], []

        async def receive():
            read.append(True)
            return messages.pop(0)

        async def send(message):
            sent.append(message)

        async def app(_scope, _receive, _send):
            routed.append(True)

        await RequestSizeLimit(app, 4)({"type": "http", "method": "POST", "headers": headers}, receive, send)
        return sent, read, routed

    for length in (b"5", b"00005", b"9" * 5000):
        sent, read, routed = asyncio.run(exercise([(b"content-length", length)], []))
        assert sent[0]["status"] == 413
        assert not read
        assert not routed
    sent, read, routed = asyncio.run(
        exercise([(b"content-length", b"00004")], [{"type": "http.request", "body": b"abcd", "more_body": False}])
    )
    assert not sent
    assert read
    assert routed
    sent, read, routed = asyncio.run(
        exercise([(b"content-length", b"4")], [{"type": "http.request", "body": b"abcde", "more_body": False}])
    )
    assert sent[0]["status"] == 413
    assert read
    assert not routed
    sent, read, routed = asyncio.run(exercise([], [{"type": "http.disconnect"}]))
    assert read
    assert not sent
    assert not routed
