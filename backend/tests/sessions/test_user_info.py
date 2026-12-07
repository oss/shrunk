"""User info remains safe when MongoDB reads or statistics writes fail."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
from pymongo.errors import ServerSelectionTimeoutError
import pytest

import shrunk.app as candidate
from shrunk.client.users import user_summary_pipeline


@pytest.mark.parametrize("failure", ["lookup", "statistics"])
def test_user_info_failures_are_safe(app, monkeypatch, failure):
    cursor = SimpleNamespace(to_list=AsyncMock(return_value=[{"roles": ["admin"]}]))
    users = SimpleNamespace(
        find_one=AsyncMock(return_value=None), insert_one=AsyncMock(), aggregate=AsyncMock(return_value=cursor)
    )
    statistics = SimpleNamespace(find_one_and_update=AsyncMock())
    connection = SimpleNamespace(close=AsyncMock())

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

    monkeypatch.setattr(candidate, "AsyncMongoClient", Mongo)
    settings = app.state.settings
    if failure == "lookup":
        users.aggregate.side_effect = ServerSelectionTimeoutError("private database details")

    with TestClient(candidate.create_app(settings), base_url="http://localhost") as client:
        assert client.post("/api/core/devlogins/admin").status_code == 200
        if failure == "statistics":

            async def fail(*_args, **_kwargs):
                raise ServerSelectionTimeoutError("private database details")

            statistics.find_one_and_update.side_effect = fail
        response = client.get("/api/core/user/info", headers={"X-Request-ID": "userinfo-failure"})

    assert response.status_code == (500 if failure == "lookup" else 200)
    assert "private database details" not in response.text
    assert response.headers["content-type"].startswith("application/json")
    assert response.headers["x-request-id"] == "userinfo-failure"
    if failure == "lookup":
        assert response.json() == {
            "error": {
                "code": "INTERNAL_SERVER_ERROR",
                "message": "The server could not complete this request. Please try again.",
            }
        }
    else:
        assert response.json() == {
            "netid": "DEV_ADMIN",
            "privileges": ["admin"],
            "motd": settings.motd,
        }
    users.aggregate.assert_awaited_once_with(user_summary_pipeline("DEV_ADMIN"))
    assert statistics.find_one_and_update.call_args.args[0] == {
        "endpoint": "user.get_user_info",
        "netid": "DEV_ADMIN",
    }
    assert "set-cookie" not in response.headers
    connection.close.assert_awaited_once()
