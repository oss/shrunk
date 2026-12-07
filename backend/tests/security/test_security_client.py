"""Safe Browsing request and failure contracts, without MongoDB or network access."""

import json
import asyncio
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, Mock

import pytest
import requests
from bson import ObjectId

from shrunk.client.security import security_state_defaults
from shrunk.client import security_async
from shrunk.client.exceptions import (
    InvalidStateChange,
    LinkIsPendingOrRejected,
    NoSuchObjectException,
    SecurityServiceUnavailable,
)
from shrunk.settings import Settings
from pydantic import SecretStr


@pytest.fixture
def security(monkeypatch):
    database = SimpleNamespace(
        unsafe_links=SimpleNamespace(find_one=AsyncMock(return_value=None), update_one=AsyncMock()),
        security_settings=SimpleNamespace(update_one=AsyncMock(), find_one_and_update=AsyncMock()),
    )
    state = {"enabled": True, "latest_status": "ON"}
    database.security_settings.update_one.side_effect = lambda _query, update, **_kwargs: state.update(update["$set"])
    database.security_settings.find_one_and_update.side_effect = lambda _query, update, **_kwargs: _toggle_state(
        state, update
    )
    monkeypatch.setattr(security_async, "get_security_state", AsyncMock(return_value=state))
    return SimpleNamespace(
        db=database,
        state=state,
        logger=Mock(),
        settings=Settings.model_construct(
            google_safebrowse_enabled=True,
            google_safebrowse_api_key=SecretStr("test-api-key"),
        ),
    )


def check(security, url):
    return asyncio.run(security_async.security_risk_detected(security.db, url, security.settings, security.logger))


def security_status(security):
    return security.state["latest_status"] if security.state["enabled"] else "OFF"


def _toggle_state(state: dict[str, object], update: object) -> dict[str, object]:
    if isinstance(update, list):
        state["enabled"] = not state["enabled"]
        state["latest_status"] = "ON" if state["enabled"] else "OFF"
    return state.copy()


def response(body: object, status: int = 200) -> requests.Response:
    result = requests.Response()
    result.status_code = status
    result._content = json.dumps(body).encode()
    return result


@pytest.mark.parametrize(
    ("body", "detected"),
    [({}, False), ({"matches": []}, False), ({"matches": [{"threatType": "MALWARE"}]}, True)],
)
def test_google_lookup_request(security, monkeypatch: pytest.MonkeyPatch, body: object, detected: bool) -> None:
    post = Mock(return_value=response(body))
    monkeypatch.setattr("shrunk.client.security.requests.post", post)

    assert check(security, "https://example.com/path") is detected
    assert security_status(security) == "ON"
    post.assert_called_once()
    args, kwargs = post.call_args
    assert args == ("https://safebrowsing.googleapis.com/v4/threatMatches:find?key=test-api-key",)
    assert kwargs["timeout"] == 30
    assert json.loads(kwargs["data"]) == {
        "client": {"clientId": "Shrunk-Rutgers", "clientVersion": "2.2"},
        "threatInfo": {
            "threatTypes": [
                "MALWARE",
                "SOCIAL_ENGINEERING",
                "UNWANTED_SOFTWARE",
                "POTENTIALLY_HARMFUL_APPLICATION",
                "THREAT_TYPE_UNSPECIFIED",
            ],
            "platformTypes": ["ANY_PLATFORM"],
            "threatEntryTypes": ["URL"],
            "threatEntries": [{"url": "https://example.com/path"}],
        },
    }


@pytest.mark.parametrize("status", [403, 429, 500, 503])
def test_google_http_error_blocks_creation_and_reports_status(
    security, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    monkeypatch.setattr("shrunk.client.security.requests.post", Mock(return_value=response({}, status)))
    with pytest.raises(SecurityServiceUnavailable):
        check(security, "https://example.com")
    assert security_status(security) == f"Google Safe Browsing API request failed. Status code: {status}"


@pytest.mark.parametrize("error", [requests.Timeout("timeout"), requests.ConnectionError("offline")])
def test_google_transport_errors_block_creation(security, monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    post = Mock(side_effect=error)
    monkeypatch.setattr("shrunk.client.security.requests.post", post)
    with pytest.raises(SecurityServiceUnavailable):
        check(security, "https://example.com")
    assert security_status(security) == "An unknown error was detected when calling Google Safe Browsing API"


def test_invalid_google_json_blocks_creation(security, monkeypatch: pytest.MonkeyPatch) -> None:
    invalid = response({})
    invalid._content = b"not-json"
    monkeypatch.setattr("shrunk.client.security.requests.post", Mock(return_value=invalid))
    with pytest.raises(SecurityServiceUnavailable):
        check(security, "https://example.com")
    assert security_status(security) == "An unknown error was detected when calling Google Safe Browsing API"


@pytest.mark.parametrize("body", [[], {"matches": None}, {"matches": "malformed"}])
def test_malformed_google_response_blocks_creation(security, monkeypatch, body):
    monkeypatch.setattr("shrunk.client.security.requests.post", Mock(return_value=response(body)))
    with pytest.raises(SecurityServiceUnavailable):
        check(security, "https://example.com")


def test_google_error_does_not_log_the_api_key(
    security, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    failed = response({}, 403)
    failed.url = "https://safebrowsing.googleapis.com/v4/threatMatches:find?key=test-api-key"
    monkeypatch.setattr("shrunk.client.security.requests.post", Mock(return_value=failed))
    with pytest.raises(SecurityServiceUnavailable):
        check(security, "https://example.com")
    assert "test-api-key" not in caplog.text


@pytest.mark.parametrize(("enabled", "expected"), [("0", "OFF"), ("1", "ON")])
def test_security_state_defaults_follow_loaded_settings(enabled: str, expected: str) -> None:
    other_clients = SimpleNamespace(
        settings=Settings.model_construct(
            google_safebrowse_enabled=enabled == "1", google_safebrowse_api_key=SecretStr("")
        ),
        logger=Mock(),
    )
    assert security_state_defaults(other_clients.settings) == {
        "enabled": enabled == "1",
        "latest_status": expected,
    }


def test_missing_security_configuration_defaults_to_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    configured = Settings.model_construct(google_safebrowse_enabled=False, google_safebrowse_api_key=SecretStr(""))
    assert security_state_defaults(configured) == {"enabled": False, "latest_status": "OFF"}


def test_toggle_security_updates_the_visible_security_status(security) -> None:
    assert asyncio.run(security_async.toggle_security(security.db, security.settings)) is False
    assert security_status(security) == "OFF"
    assert asyncio.run(security_async.toggle_security(security.db, security.settings)) is True
    assert security_status(security) == "ON"


def test_google_http_error_before_a_response_reports_unknown_status(security, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shrunk.client.security.requests.post", Mock(side_effect=requests.HTTPError("no response")))
    with pytest.raises(SecurityServiceUnavailable):
        check(security, "https://example.com")
    assert security_status(security) == "Google Safe Browsing API request failed. Status code: unknown"


@pytest.mark.parametrize("status", ["pending", "denied", "approved"])
def test_reviewed_urls_do_not_call_google(security, monkeypatch: pytest.MonkeyPatch, status: str) -> None:
    cast(Mock, security.db).unsafe_links.find_one.side_effect = lambda query, **_kwargs: (
        {"status": status}
        if (status in ("pending", "denied") and "$or" in query)
        or (status == "approved" and query.get("status") == "approved")
        else None
    )
    post = Mock()
    monkeypatch.setattr("shrunk.client.security.requests.post", post)
    if status == "approved":
        assert check(security, "https://example.com") is False
    else:
        with pytest.raises(LinkIsPendingOrRejected):
            check(security, "https://example.com")
    post.assert_not_called()


def test_disabled_security_does_not_query_database_or_google(security, monkeypatch: pytest.MonkeyPatch) -> None:
    security.state.update(enabled=False, latest_status="OFF")
    post = Mock()
    monkeypatch.setattr("shrunk.client.security.requests.post", post)
    assert check(security, "https://example.com") is False
    assert security_status(security) == "OFF"
    cast(Mock, security.db).unsafe_links.find_one.assert_not_called()
    post.assert_not_called()


@pytest.mark.parametrize("state", ["approved", "denied"])
def test_finalized_links_cannot_be_reviewed_again(security, state):
    security.db.unsafe_links.find_one.return_value = {"status": state}
    with pytest.raises(InvalidStateChange):
        asyncio.run(security_async.reject_link(security.db, "reviewer", ObjectId()))
    security.db.unsafe_links.update_one.assert_not_awaited()


def test_missing_link_cannot_be_read_or_reviewed(security):
    with pytest.raises(NoSuchObjectException):
        asyncio.run(security_async.get_unsafe_link_document(security.db, ObjectId()))
    with pytest.raises(NoSuchObjectException):
        asyncio.run(security_async.reject_link(security.db, "reviewer", ObjectId()))


@pytest.mark.parametrize("error_type", [requests.Timeout, requests.ConnectionError, requests.HTTPError, KeyError])
def test_google_exception_details_never_expose_credentials(
    security,
    monkeypatch: pytest.MonkeyPatch,
    error_type: type[Exception],
) -> None:
    url = "https://safebrowsing.googleapis.com/v4/threatMatches:find?key=test-api-key"
    monkeypatch.setattr("shrunk.client.security.requests.post", Mock(side_effect=error_type(url)))
    with pytest.raises(SecurityServiceUnavailable):
        check(security, "https://example.com")
    logger = security.logger
    logger.warning.assert_called_once()
    assert "test-api-key" not in str(logger.warning.call_args)
    assert url not in str(logger.warning.call_args)
    assert "test-api-key" not in security_status(security)
