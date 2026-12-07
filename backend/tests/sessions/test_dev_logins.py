"""A failed developer login must not leave an authenticated session."""

from fastapi.testclient import TestClient
import pytest
from pymongo.errors import ServerSelectionTimeoutError

import shrunk.app as candidate
from shrunk.client import users_async


@pytest.mark.mongo  # The real app's rate limiter reads MongoDB.
def test_failed_dev_login_does_not_issue_session(app, monkeypatch):
    def fail(*_args, **_kwargs):
        raise ServerSelectionTimeoutError("private database details")

    monkeypatch.setattr(users_async, "initialize_user", fail)
    settings = app.state.settings
    with TestClient(candidate.create_app(settings), base_url="http://localhost") as client:
        response = client.post("/api/core/devlogins/user")
        assert response.status_code == 500
        assert "set-cookie" not in response.headers
        assert client.get("/api/core/user/info").json() == {"netid": "", "privileges": []}
    assert "private database details" not in response.text
