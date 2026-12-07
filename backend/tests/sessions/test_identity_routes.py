"""Identity mutation failures preserve safe errors and actor context."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
from pymongo.errors import ServerSelectionTimeoutError

import shrunk.app as candidate


def test_create_user_write_failure(app, monkeypatch):
    settings = app.state.settings
    users = SimpleNamespace(
        find_one=AsyncMock(side_effect=[None, {"roles": [{"role": "admin"}]}, None]),
        insert_one=AsyncMock(),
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
    with TestClient(candidate.create_app(settings)) as client:
        assert client.post("/api/core/devlogins/admin").status_code == 200

        def fail(*_args, **_kwargs):
            raise ServerSelectionTimeoutError("private database details")

        users.insert_one.side_effect = fail
        response = client.post("/api/core/user", json={"netid": "DEV_NEW", "roles": ["facstaff"]})
    assert response.status_code == 500
    assert "set-cookie" not in response.headers
    assert "private database details" not in response.text
    users.insert_one.assert_awaited_once()
    assert statistics.find_one_and_update.call_args.args[0] == {"endpoint": "user.create_user", "netid": "DEV_ADMIN"}
    connection.close.assert_awaited_once()
