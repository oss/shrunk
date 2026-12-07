"""FastAPI lifecycle and contract checks; test-only routes exercise compatibility helpers."""

from datetime import datetime, timezone
import json
import io
import logging
import subprocess
import sys
import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock

from bson import ObjectId
from fastapi import Request
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner
from pydantic import BaseModel
from pymongo.errors import ServerSelectionTimeoutError
import pytest

import shrunk.app as candidate
from shrunk.api_errors import ApiProblem
from shrunk.api.session import establish_session
from shrunk.http import LegacyJSONResponse
from shrunk.settings import Settings


def test_fastapi_import_does_not_load_flask():
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; from pydantic import SecretStr; from shrunk.app import create_app; "
            "from shrunk.settings import Settings; settings = Settings.model_construct("
            "environment='development', db_host='localhost', db_port=27017, db_name='test', secret_key=SecretStr('test-key')); "
            "create_app(settings); "
            "assert 'flask' not in sys.modules",
        ],
        check=True,
    )


def test_security_headers_cover_success_and_error_responses(foundation):
    with TestClient(foundation.app) as client:
        for path in ("/api/core/health", "/api/core/no-such-route"):
            response = client.get(path)
            assert response.headers["x-content-type-options"] == "nosniff"
            assert response.headers["x-frame-options"] == "DENY"
            assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"


def test_token_bearing_paths_are_redacted_even_when_no_route_matches(foundation):
    token = "private-not-a-valid-token"
    assert candidate.safe_log_path(f"/api/core/access_request/{token}/accept") == "/api/core/access_request/[redacted]"
    assert (
        candidate.safe_log_path(f"/api/core/request/resolve/{token}/accept") == "/api/core/request/resolve/[redacted]"
    )
    with TestClient(foundation.app) as client:
        response = client.get(f"/api/core/access_request/{token}/accept")
        assert response.status_code == 404
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["cache-control"] == "no-store"


def test_security_service_failure_has_json_response_on_public_api(foundation):
    from shrunk.client.exceptions import SecurityServiceUnavailable

    @foundation.app.get("/api/v1/__test/unavailable")
    async def unavailable():
        raise SecurityServiceUnavailable

    with TestClient(foundation.app) as client:
        response = client.get("/api/v1/__test/unavailable")
        assert response.status_code == 503
        assert response.headers["retry-after"] == "60"
        assert response.json()["error"]["code"] == "SECURITY_SERVICE_UNAVAILABLE"


def test_core_mutations_reject_cross_origin_browser_requests(foundation):
    calls = []

    @foundation.app.post("/api/core/__test/origin")
    async def mutation():
        calls.append(True)
        return {}

    with TestClient(foundation.app) as client:
        path = "/api/core/__test/origin"
        for headers in (
            {"Origin": "https://evil.example"},
            {"Origin": "null"},
            {"Sec-Fetch-Site": "cross-site"},
            {"Sec-Fetch-Site": "same-site"},
        ):
            assert client.post(path, headers=headers).status_code == 403
        duplicate_origins = [("Origin", foundation.settings.public_origin), ("Origin", "https://evil.example")]
        assert client.post(path, headers=duplicate_origins).status_code == 403
        assert calls == []
        assert (
            client.post(
                path, headers={"Origin": foundation.settings.public_origin, "Sec-Fetch-Site": "same-origin"}
            ).status_code
            == 200
        )
        assert client.post(path).status_code == 200
        assert len(calls) == 2


@pytest.fixture
def foundation(tmp_path, monkeypatch):
    config = tmp_path / ".env"
    config.write_text(
        "SHRUNK_DB_HOST=localhost\nSHRUNK_DB_PORT=27017\nSHRUNK_DB_NAME=test\n"
        "SHRUNK_ENV=development\nSESSION_COOKIE_SECURE=0\nSHRUNK_ALLOWED_HOSTS=testserver\nSHRUNK_SECRET_KEY=shared-test-key\nSHRUNK_MOTD=Welcome\nSESSION_COOKIE_DOMAIN=\n"
    )
    settings = Settings(_env_file=config)
    database = SimpleNamespace(
        command=AsyncMock(
            return_value={"isWritablePrimary": True, "setName": "rs0", "logicalSessionTimeoutMinutes": 30}
        ),
        endpoint_statistics=SimpleNamespace(find_one_and_update=AsyncMock()),
        browser_sessions=SimpleNamespace(
            find_one=AsyncMock(return_value={"independent_eligibility": True}),
            insert_one=AsyncMock(),
            delete_one=AsyncMock(),
        ),
    )
    connection = SimpleNamespace(close=AsyncMock())
    factory_calls = []

    class Mongo:
        def __init__(self, **options):
            factory_calls.append(options)

        def __getitem__(self, name):
            assert name == settings.db_name
            return database

        close = connection.close

    monkeypatch.setattr(candidate, "AsyncMongoClient", Mongo)
    monkeypatch.setattr(candidate, "consume_limit", AsyncMock(return_value=0))
    app = candidate.create_app(settings)
    return SimpleNamespace(
        settings=settings,
        app=app,
        db=database,
        connection=connection,
        factory_calls=factory_calls,
    )


def test_database_outage_recovery_and_shutdown(foundation):
    assert foundation.factory_calls == []
    with TestClient(foundation.app) as client:
        assert len(foundation.factory_calls) == 1
        foundation.db.command.assert_not_awaited()
        foundation.db.command.side_effect = ServerSelectionTimeoutError("down")
        assert client.get("/api/core/health").json() == {}
        response = client.get("/api/core/ready")
        assert response.status_code == 503
        assert response.json() == {}
        foundation.db.command.side_effect = None
        assert client.get("/api/core/ready").status_code == 200
        foundation.db.endpoint_statistics.find_one_and_update.assert_not_awaited()
    foundation.connection.close.assert_awaited_once()
    assert foundation.factory_calls[0]["connect"] is False
    assert foundation.factory_calls[0]["readPreference"] == "primary"


def test_missing_and_empty_motd(foundation):
    for value, status in [(None, 404), ("", 200)]:
        settings = foundation.settings.model_copy(update={"motd": value})
        app = candidate.create_app(settings)
        with TestClient(app) as client:
            response = client.get("/api/core/motd")
        assert response.status_code == status
        assert response.content == b""


def test_endpoint_statistics_keep_legacy_name_and_fail_open(foundation):
    with TestClient(foundation.app) as client:
        assert client.get("/api/core/enabled").status_code == 200
        call = foundation.db.endpoint_statistics.find_one_and_update.call_args
        assert call.args[0] == {"endpoint": "get_features_flag", "netid": None}
        foundation.db.endpoint_statistics.find_one_and_update.side_effect = ServerSelectionTimeoutError("down")
        assert client.get("/api/core/enabled").status_code == 200


def add_session_route(app):
    @app.api_route("/__test/session", methods=["GET", "POST", "DELETE"])
    async def session(request: Request):
        if request.method == "POST":
            await establish_session(request, "alice")
        elif request.method == "DELETE":
            request.session.clear()
        return dict(request.session)


def test_cookie_round_trip_and_logout(foundation):
    add_session_route(foundation.app)
    cookie_name = foundation.settings.session_cookie_name
    assert cookie_name != "session"
    with TestClient(foundation.app) as client:
        client.cookies.set("session", "old-flask-cookie")
        response = client.get("/__test/session")
        assert response.json() == {}
        assert "Cookie" in response.headers["vary"]
        changed = client.post("/__test/session")
        assert changed.json()["user"] == {"netid": "alice"}
        assert changed.json()["sid"]
        assert cookie_name in changed.cookies
        cookie = changed.headers["set-cookie"].lower()
        assert "domain=" not in cookie
        assert "httponly" in cookie
        assert "path=/" in cookie
        assert "max-age=28800" in cookie
        assert "samesite=lax" in cookie
        assert client.get("/__test/session").json() == changed.json()
        foundation.db.browser_sessions.find_one.side_effect = ServerSelectionTimeoutError("down")
        assert client.get("/api/core/health").status_code == 200
        assert client.get("/__test/session").status_code == 500
        foundation.db.browser_sessions.find_one.side_effect = None
        cleared = client.request("DELETE", "/__test/session")
        assert cleared.json() == {}
        cleared_cookie = cleared.headers["set-cookie"].lower()
        assert f"{cookie_name}=null;" in cleared_cookie
        assert "expires=thu, 01 jan 1970" in cleared_cookie
        assert client.get("/__test/session").json() == {}


def test_cookie_security_settings_are_applied(foundation):
    settings = foundation.settings.model_copy(
        update={
            "session_cookie_domain": "example.test",
            "session_cookie_path": "/protected",
            "session_cookie_secure": True,
            "session_cookie_samesite": "strict",
        }
    )
    app = candidate.create_app(settings)
    add_session_route(app)
    with TestClient(app) as client:
        response = client.post("/__test/session")
    cookie = response.headers["set-cookie"].lower()
    assert "domain=example.test" in cookie
    assert "path=/protected" in cookie
    assert "secure" in cookie
    assert "httponly" in cookie
    assert "samesite=strict" in cookie


def test_errors_serialization_and_audit_fields(foundation):
    from shrunk.logging import JsonFormatter

    log_stream = io.StringIO()
    handler = logging.StreamHandler(log_stream)
    handler.setFormatter(JsonFormatter())
    foundation.app.state.logger.addHandler(handler)

    class Input(BaseModel):
        count: int

    @foundation.app.post("/api/core/__test/input")
    @foundation.app.post("/__test/input")
    async def input_route(body: Input):
        return body

    @foundation.app.get("/api/core/__test/problem")
    async def problem():
        raise ApiProblem(409, "CONFLICT", "Conflict", fields={"name": "Taken"})

    @foundation.app.get("/api/core/__test/failure")
    async def failure():
        raise RuntimeError("private details")

    @foundation.app.get("/__test/bson")
    async def bson():
        return LegacyJSONResponse(
            {"_id": ObjectId("665200000000000000000001"), "time": datetime(2026, 1, 1, tzinfo=timezone.utc)}
        )

    with TestClient(foundation.app) as client:
        assert client.get("/api/core/__test/problem").json()["error"]["fields"] == {"name": "Taken"}
        invalid = client.post("/__test/input", json={"count": []})
        assert invalid.status_code == 400
        assert invalid.headers["content-type"].startswith("text/html")
        core_invalid = client.post("/api/core/__test/input", json={"count": []})
        assert core_invalid.status_code == 400
        assert core_invalid.json()["error"]["code"] == "INVALID_REQUEST"
        assert "count" in core_invalid.json()["error"]["fields"]
        malformed = client.post("/api/core/__test/input", content="{", headers={"content-type": "application/json"})
        assert malformed.status_code == 400
        assert malformed.json()["error"]["code"] == "INVALID_JSON"
        response = client.get("/api/core/__test/failure", headers={"X-Request-ID": "audit-test"})
        assert response.status_code == 500
        assert response.headers["x-request-id"] == "audit-test"
        assert "private details" not in response.text
        assert response.json()["error"]["code"] == "INTERNAL_SERVER_ERROR"
        assert client.get("/__test/bson").json() == {
            "_id": "665200000000000000000001",
            "time": "2026-01-01T00:00:00+00:00",
        }
        for path in ["/api/core/missing", "/api/core/health/"]:
            assert client.get(path).json()["error"]["code"] == "NOT_FOUND"
    entries = [json.loads(line) for line in log_stream.getvalue().splitlines() if line.startswith("{")]
    foundation.app.state.logger.removeHandler(handler)
    audit = next(
        entry for entry in entries if entry.get("request_id") == "audit-test" and entry.get("status_code") == 500
    )
    assert audit["event_type"] == "security"
    assert audit["outcome"] == "failure"
    assert "duration_ms" in audit
    assert audit["method"] == "GET"


def test_tampered_and_expired_cookies(foundation, monkeypatch):
    import time

    add_session_route(foundation.app)
    signer = TimestampSigner(foundation.settings.secret_key.get_secret_value())
    data = base64.b64encode(json.dumps({"user": {"netid": "alice"}}).encode())
    with monkeypatch.context() as patch:
        patch.setattr(TimestampSigner, "get_timestamp", lambda _self: int(time.time()) - 2678401)
        expired = signer.sign(data).decode()
    valid = signer.sign(data).decode()
    with TestClient(foundation.app) as client:
        for cookie in [expired, valid + "invalid"]:
            client.cookies.set(foundation.settings.session_cookie_name, cookie)
            assert client.get("/__test/session").json() == {}


@pytest.mark.parametrize("fail", [False, True])
def test_contract_visit_recorded_before_handler_and_attempted_once(foundation, fail):
    from fastapi import APIRouter
    from shrunk.http import ContractRoute
    from pymongo.errors import PyMongoError

    collection = foundation.db.endpoint_statistics
    if fail:
        collection.find_one_and_update.side_effect = PyMongoError("controlled statistics failure")
    router = APIRouter(route_class=ContractRoute)

    @router.get("/api/core/__test/visit-timing", name="test.visit_timing")
    async def view():
        assert collection.find_one_and_update.await_count == 1
        return {"ok": True}

    foundation.app.include_router(router)
    with TestClient(foundation.app) as client:
        reply = client.get("/api/core/__test/visit-timing")
    assert reply.status_code == 200
    assert reply.json() == {"ok": True}
    assert collection.find_one_and_update.await_count == 1
    assert collection.find_one_and_update.call_args.args[0] == {"endpoint": "test.visit_timing", "netid": None}


@pytest.mark.parametrize("fail_close", [False, True])
def test_geoip_reader_is_reused_off_loop_and_closed_with_mongo(foundation, monkeypatch, fail_close):
    import asyncio
    from contextlib import nullcontext
    from shrunk.api import redirects

    calls = []

    def off_loop():
        with pytest.raises(RuntimeError, match="no running event loop"):
            asyncio.get_running_loop()

    class Geoip:
        def __init__(self, *, GEOLITE_PATH):
            off_loop()
            assert GEOLITE_PATH == foundation.settings.geolite_path
            calls.append("open")

        def get_location_codes(self, ip):
            off_loop()
            assert ip == "172.31.0.1"
            calls.append("lookup")
            return "NJ", "US"

        def close(self):
            off_loop()
            calls.append("close")
            if fail_close:
                raise RuntimeError("controlled reader close failure")

    monkeypatch.setattr(redirects, "GeoipClient", Geoip)

    @foundation.app.get("/__test/geoip")
    async def geoip(request: Request):
        assert await redirects.location_codes(request, "172.31.0.1") == ("NJ", "US")
        assert await redirects.location_codes(request, "172.31.0.1") == ("NJ", "US")
        return {}

    with pytest.raises(RuntimeError, match="controlled reader close failure") if fail_close else nullcontext():
        with TestClient(foundation.app) as client:
            assert client.get("/__test/geoip").status_code == 200
    assert calls == ["open", "lookup", "lookup", "close"]
    foundation.connection.close.assert_awaited_once()


def test_development_cookie_honors_httponly_configuration(foundation):
    settings = foundation.settings.model_copy(update={"session_cookie_httponly": False})
    app = candidate.create_app(settings)
    add_session_route(app)
    with TestClient(app) as client:
        response = client.post("/__test/session")
    assert response.status_code == 200
    assert "httponly" not in response.headers["set-cookie"].lower()
