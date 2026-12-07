"""Developer login behavior over HTTP."""

from datetime import datetime

import pytest

from tests.wire import COLLECTIONS
from tests.wire import servers

ACCOUNTS = {
    "user": ("DEV_USER", "Dev User", "whitelisted"),
    "guest": ("DEV_GUEST", "Dev Guest", "guest"),
    "whitelisted": ("DEV_WHITELISTED", "Dev Whitelisted", "whitelisted"),
    "facstaff": ("DEV_FACSTAFF", "Dev FacStaff", "facstaff"),
    "power": ("DEV_PWR_USER", "Dev Power user", "power_user"),
    "admin": ("DEV_ADMIN", "Dev Admin", "admin"),
}


@pytest.fixture(scope="module")
def dev_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("dev-logins"),
    ) as subjects:
        yield subjects


@pytest.mark.parametrize("kind", ACCOUNTS)
def test_dev_login(dev_servers, kind):
    netid, display_name, role = ACCOUNTS[kind]
    path = f"/api/core/devlogins/{kind}"
    client, db = dev_servers
    client.cookies.clear()
    for name in COLLECTIONS:
        db[name].delete_many({})
    responses = [dev_servers[0].post(path)]
    response, (client, db) = (responses[0], dev_servers)
    assert response.status_code == 200
    assert response.content == b'{"status":"success"}\n'
    assert "httponly" in response.headers["set-cookie"].lower()
    assert "path=/" in response.headers["set-cookie"].lower()
    assert response.headers["vary"] == "Cookie"
    user = db.users.find_one({"netid": netid})
    assert user["roles"][0]["role"] == role
    assert user["roles"][0]["granted_by"] == "system"
    assert user["roles"][0]["comment"] == ""
    assert isinstance(user["date_created"], datetime)
    assert isinstance(user["roles"][0]["time_granted"], datetime)
    assert db.endpoint_statistics.find_one({"endpoint": f"devlogins.{kind}", "netid": None})["count"] == 1
    assert client.get("/api/core/user/info").json()["privileges"] == [role]
    assert client.post(path).status_code == 200
    assert db.users.find_one({"netid": netid}) == user
    db.users.update_one({"netid": netid}, {"$set": {"roles": [{"role": "blacklisted"}]}})
    assert client.post(path).status_code == 200
    assert client.get("/api/core/user/info").json()["privileges"] == ["blacklisted"]
    cookie = client.cookies.get("shrunk_session")
    # OPTIONS / wrong methods never run the handler or replace the cookie.
    for method, status in [("OPTIONS", 200), ("GET", 405), ("HEAD", 405), ("DELETE", 405)]:
        response = client.request(method, path)
        assert response.status_code == status
        assert "set-cookie" not in response.headers
        assert client.cookies.get("shrunk_session") == cookie
    assert client.post(path + "/").status_code == 404


@pytest.fixture(scope="module")
def disabled_dev_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("disabled-dev-logins"),
        SHRUNK_DEV_LOGINS="0",
    ) as subjects:
        yield subjects


@pytest.mark.parametrize("kind", ACCOUNTS)
def test_disabled_dev_login(disabled_dev_servers, kind):
    responses = [disabled_dev_servers[0].post(f"/api/core/devlogins/{kind}")]
    response, (_client, db) = (responses[0], disabled_dev_servers)
    assert response.status_code == 404
    assert "set-cookie" not in response.headers
    assert db.users.count_documents({}) == 0
