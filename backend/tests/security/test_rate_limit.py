"""Shared request limits cover concurrent workers and do not trust client headers."""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock
from urllib.parse import urlsplit

from fastapi.testclient import TestClient
from pymongo import AsyncMongoClient
from pymongo.errors import DuplicateKeyError, PyMongoError, ServerSelectionTimeoutError
import pytest

import shrunk.app as application
from shrunk.rate_limit import consume_limit


@pytest.fixture(autouse=True)
def fixed_request_time(monkeypatch):
    instant = datetime.now(timezone.utc)

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant

    monkeypatch.setattr(application, "datetime", FixedDatetime)


def test_atomic_limit_is_shared_across_connections(db):
    async def exercise():
        async with (
            AsyncMongoClient(**db.settings.mongo_options()) as first,
            AsyncMongoClient(**db.settings.mongo_options()) as second,
        ):
            now = datetime.now(timezone.utc)
            results = await asyncio.gather(
                *(
                    consume_limit(connection[db.db.name], "private-key", "token", "private-token", 5, now)
                    for connection in [first, second] * 10
                )
            )
        assert sum(result == 0 for result in results) == 5
        assert sum(result > 0 for result in results) == 15

    asyncio.run(exercise())
    record = db.db.rate_limits.find_one()
    assert record["count"] == 20
    assert "private-token" not in str(record)
    assert "private-key" not in str(record)


@pytest.mark.parametrize("retry_record", [{"count": 2}, None])
def test_concurrent_counter_creation_retries_without_losing_increment(retry_record):
    from types import SimpleNamespace

    update = AsyncMock(side_effect=[DuplicateKeyError("raced"), retry_record])
    db = SimpleNamespace(rate_limits=SimpleNamespace(find_one_and_update=update))
    now = datetime(2026, 11, 2, tzinfo=timezone.utc)
    if retry_record is None:
        with pytest.raises(PyMongoError):
            asyncio.run(consume_limit(db, "secret", "ip", "192.0.2.1", 1, now))
    else:
        assert asyncio.run(consume_limit(db, "secret", "ip", "192.0.2.1", 1, now)) == 60
    assert update.await_count == 2
    assert update.await_args_list[1].args[1] == {"$inc": {"count": 1}}
    assert update.await_args_list[0].args[0] == update.await_args_list[1].args[0]


def test_ip_limit_cannot_be_bypassed_with_forwarded_header(db, monkeypatch):
    monkeypatch.setattr(application, "IP_REQUESTS_PER_MINUTE", 2)
    monkeypatch.setattr(application, "USER_REQUESTS_PER_MINUTE", 50)
    settings = db.settings.model_copy(
        update={
            "rate_limit_multiplier": 1,
        }
    )
    with TestClient(application.create_app(settings), client=("192.0.2.1", 1234)) as client:
        assert client.get("/api/core/enabled").status_code == 200
        assert client.get("/api/core/enabled", headers={"X-Forwarded-For": "203.0.113.1"}).status_code == 200
        response = client.get("/api/core/enabled", headers={"X-Forwarded-For": "203.0.113.2"})
        assert response.status_code == 429
        assert int(response.headers["retry-after"]) > 0
        assert response.json()["error"]["code"] == "RATE_LIMITED"
        assert client.get("/api/core/health").status_code == 200


def test_token_limit_applies_across_ips(db, monkeypatch):
    monkeypatch.setattr(application, "IP_REQUESTS_PER_MINUTE", 50)
    monkeypatch.setattr(application, "TOKEN_REQUESTS_PER_MINUTE", 1)
    settings = db.settings.model_copy(
        update={
            "rate_limit_multiplier": 1,
        }
    )
    first_app, second_app = application.create_app(settings), application.create_app(settings)
    with (
        TestClient(first_app, client=("192.0.2.1", 1234)) as first,
        TestClient(second_app, client=("192.0.2.2", 1234)) as second,
    ):
        headers = {"Authorization": "Bearer arbitrary-private-token"}
        assert first.get("/api/v1/not-a-route", headers=headers).status_code == 404
        assert (
            second.get(
                "/api/v1/not-a-route", headers={"Authorization": "Bearer " + " " * 2050 + "arbitrary-private-token"}
            ).status_code
            == 429
        )
    assert "arbitrary-private-token" not in str(list(db.db.rate_limits.find()))


def test_signed_in_user_limit_applies_across_ips(db, monkeypatch):
    monkeypatch.setattr(application, "IP_REQUESTS_PER_MINUTE", 50)
    monkeypatch.setattr(application, "USER_REQUESTS_PER_MINUTE", 1)
    settings = db.settings.model_copy(
        update={
            "rate_limit_multiplier": 1,
        }
    )
    first_app, second_app = application.create_app(settings), application.create_app(settings)
    with (
        TestClient(first_app, client=("192.0.2.1", 1234)) as first,
        TestClient(second_app, client=("192.0.2.2", 1234)) as second,
    ):
        assert first.post("/api/core/devlogins/user").status_code == 200
        second.cookies.set(settings.session_cookie_name, first.cookies.get(settings.session_cookie_name))
        assert first.get("/api/core/user/info").status_code == 200
        assert second.get("/api/core/user/info").status_code == 429


def test_limiter_database_error_fails_closed(db, monkeypatch):
    settings = db.settings.model_copy(
        update={
            "rate_limit_multiplier": 1,
        }
    )
    monkeypatch.setattr(application, "consume_limit", AsyncMock(side_effect=ServerSelectionTimeoutError("private")))
    with TestClient(application.create_app(settings), client=("192.0.2.1", 1234)) as client:
        response = client.get("/api/core/enabled")
        assert response.status_code == 503
        assert "private" not in response.text
        assert client.get("/api/core/health").status_code == 200


def test_production_enforces_limit_without_development_opt_in(db, monkeypatch):
    monkeypatch.setattr(application, "IP_REQUESTS_PER_MINUTE", 1)
    settings = db.settings.model_copy(
        update={
            "rate_limit_multiplier": 1,
            "environment": "production",
        }
    )
    with TestClient(application.create_app(settings), client=("192.0.2.1", 1234)) as client:
        headers = {"Host": urlsplit(settings.public_origin).netloc}
        assert client.get("/api/core/enabled", headers=headers).status_code == 200
        assert client.get("/api/core/enabled", headers=headers).status_code == 429


@pytest.mark.parametrize("path", ["/api/core/health", "/api/core/ready"])
def test_only_health_probe_methods_bypass_rate_limit(db, path, monkeypatch):
    monkeypatch.setattr(application, "IP_REQUESTS_PER_MINUTE", 1)
    settings = db.settings.model_copy(
        update={
            "rate_limit_multiplier": 1,
        }
    )
    with TestClient(application.create_app(settings), client=("192.0.2.1", 1234)) as client:
        assert client.post(path).status_code == 405
        assert client.post(path).status_code == 429
        assert client.get(path).status_code == 200


def test_production_rejects_host_and_forwarded_host_spoofing(db):
    settings = db.settings.model_copy(
        update={"rate_limit_multiplier": 1, "environment": "production", "allowed_hosts": "alt.example"}
    )
    with TestClient(application.create_app(settings), client=("192.0.2.1", 1234)) as client:
        assert client.get("/api/core/enabled", headers={"Host": "evil.example"}).status_code == 400
        assert client.get("/api/core/health", headers={"Host": "probe.internal"}).status_code == 200
        response = client.get(
            "/api/core/enabled",
            headers={"Host": urlsplit(settings.public_origin).netloc, "X-Forwarded-Host": "evil.example"},
        )
        assert response.status_code == 200
        assert client.get("/api/core/enabled", headers={"Host": "alt.example"}).status_code == 200


@pytest.mark.parametrize("path", ["/short-alias", "/api/core/t/pixel.gif"])
@pytest.mark.parametrize("failure", ["exhausted", "store-error"])
def test_public_link_reads_do_not_consume_management_limits(db, monkeypatch, path, failure):
    limiter = AsyncMock(return_value=60) if failure == "exhausted" else AsyncMock(side_effect=PyMongoError("down"))
    monkeypatch.setattr(application, "consume_limit", limiter)
    with TestClient(application.create_app(db.settings)) as client:
        assert client.get(path).status_code == 404
    limiter.assert_not_awaited()


@pytest.mark.parametrize("login_path", ["/login", "/sign-in", "/api/core/t/sso"])
def test_sso_callback_retains_rate_limits(db, monkeypatch, login_path):
    limiter = AsyncMock(return_value=60)
    monkeypatch.setattr(application, "consume_limit", limiter)
    settings = db.settings.model_copy(update={"sso_login_url": login_path})
    with TestClient(application.create_app(settings)) as client:
        assert client.get(login_path).status_code == 429
    limiter.assert_awaited_once()
