"""FastAPI login sessions are cleared on logout, including after access changes."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
from pydantic import SecretStr
from pymongo.errors import ServerSelectionTimeoutError
import pytest

import shrunk.app as candidate


def fake_mongo(users, statistics, connection):
    class Mongo:
        def __init__(self, **_options):
            pass

        def __getitem__(self, _name):
            return SimpleNamespace(
                rate_limits=SimpleNamespace(find_one_and_update=AsyncMock(return_value={"count": 1})),
                users=users,
                endpoint_statistics=statistics,
                browser_sessions=SimpleNamespace(
                    find_one=AsyncMock(return_value={"independent_eligibility": True}),
                    insert_one=AsyncMock(),
                    delete_one=AsyncMock(),
                ),
            )

        close = connection.close

    return Mongo


@pytest.mark.parametrize("blacklisted", [False, True])
def test_existing_regular_session_logout(app, monkeypatch, blacklisted):
    user = {"roles": []}
    users = SimpleNamespace(
        find_one=AsyncMock(return_value=user),
        insert_one=AsyncMock(),
        update_one=AsyncMock(),
    )
    statistics = SimpleNamespace(find_one_and_update=AsyncMock())
    connection = SimpleNamespace(close=AsyncMock())
    monkeypatch.setattr(candidate, "AsyncMongoClient", fake_mongo(users, statistics, connection))
    settings = app.state.settings.model_copy(update={"sso_proxy_secret": SecretStr("session-test-key")})

    with TestClient(candidate.create_app(settings), base_url="http://localhost") as client:
        login = client.get(
            settings.sso_login_url,
            headers={
                "X-Shrunk-SSO-Key": "session-test-key",
                "X-Shrunk-Netid": "regular",
                "X-Shrunk-Employee-Type": "STAFF",
            },
            follow_redirects=False,
        )
        assert login.status_code == 302
        if blacklisted:
            user["roles"] = [{"role": "blacklisted"}]

        response = client.post("/api/core/logout")

        assert response.status_code == 200
        assert response.json() == {"redirect-to": "/shibboleth/Logout"}
        assert "shrunk_session=" in response.headers["set-cookie"]
        assert "expires=thu, 01 jan 1970" in response.headers["set-cookie"].lower()
        assert client.get("/api/core/user/info").json() == {"netid": "", "privileges": []}
    connection.close.assert_awaited_once()


def test_logout_statistics_failure_still_clears_cookie(app, monkeypatch):
    users = SimpleNamespace(find_one=AsyncMock(return_value=None), insert_one=AsyncMock())
    statistics = SimpleNamespace(find_one_and_update=AsyncMock())
    connection = SimpleNamespace(close=AsyncMock())
    monkeypatch.setattr(candidate, "AsyncMongoClient", fake_mongo(users, statistics, connection))
    settings = app.state.settings

    with TestClient(candidate.create_app(settings), base_url="http://localhost") as client:
        assert client.post("/api/core/devlogins/user").status_code == 200

        async def fail(*_args, **_kwargs):
            raise ServerSelectionTimeoutError("private database details")

        statistics.find_one_and_update.side_effect = fail
        response = client.post("/api/core/logout")

        assert response.status_code == 200
        assert response.content == b"{}\n"
        assert "expires=thu, 01 jan 1970" in response.headers["set-cookie"].lower()
        assert client.get("/api/core/user/info").json() == {"netid": "", "privileges": []}
    assert any(
        call.args[0] == {"endpoint": "logout", "netid": "DEV_USER"}
        for call in statistics.find_one_and_update.call_args_list
    )
    connection.close.assert_awaited_once()
