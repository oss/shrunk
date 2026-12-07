"""SSO failures preserve safe responses and session write ordering."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
from pydantic import SecretStr
from pymongo.errors import ServerSelectionTimeoutError
import pytest
from shrunk.models.session import SSOAttributes, sso_roles
from shrunk.settings import Settings


@pytest.mark.parametrize(
    ("value", "accepted"),
    [
        (None, False),
        ("", False),
        ("0", False),
        ("false", False),
        ("unknown", False),
        ("1", True),
        ("true", True),
        ("TRUE", True),
    ],
)
def test_required_second_factor_needs_an_affirmative_value(value, accepted):
    attributes = SSOAttributes(netid="staff", employeeType="STAFF", twoFactorAuth=value)
    assert attributes.has_two_factor_auth is accepted
    settings = Settings.model_construct(require_2fa=True, super_admin="root")
    assert sso_roles(attributes, [], settings) == (["facstaff"] if accepted else None)


import shrunk.app as candidate


@pytest.mark.parametrize("failure", ["lookup", "write", "statistics"])
def test_sso_database_failures(app, monkeypatch, failure):
    key = "sso-integration-key"
    settings = app.state.settings.model_copy(update={"sso_proxy_secret": SecretStr(key)})
    users = SimpleNamespace(
        find_one=AsyncMock(return_value={"roles": [{"role": "whitelisted"}]}),
        update_one=AsyncMock(),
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
                    find_one=AsyncMock(return_value={"valid": True}), insert_one=AsyncMock(), delete_one=AsyncMock()
                ),
            )

        close = connection.close

    def fail(*_args, **_kwargs):
        raise ServerSelectionTimeoutError("private database details")

    monkeypatch.setattr(candidate, "AsyncMongoClient", Mongo)
    if failure == "lookup":
        users.find_one.side_effect = fail
    elif failure == "write":
        users.update_one.side_effect = fail
    else:
        statistics.find_one_and_update.side_effect = fail

    with TestClient(candidate.create_app(settings), base_url="http://localhost") as client:
        response = client.get(
            settings.sso_login_url,
            headers={
                "X-Shrunk-SSO-Key": key,
                "X-Shrunk-Netid": "staff",
                "X-Shrunk-Employee-Type": "STAFF",
            },
            follow_redirects=False,
        )

    assert response.status_code == (302 if failure == "statistics" else 500)
    assert "private database details" not in response.text
    assert ("set-cookie" in response.headers) == (failure == "statistics")
    assert statistics.find_one_and_update.call_args.args[0] == {"endpoint": "sso_login", "netid": None}
    connection.close.assert_awaited_once()
