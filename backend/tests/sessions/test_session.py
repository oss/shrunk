"""Exercise real Set-Cookie/Cookie headers without constructing signed sessions."""

import pytest
from tests.wire import SESSION_COOKIE_NAME


def test_login_cookie_and_logout(http_client, test_config):
    cookie_name = test_config.get("SESSION_COOKIE_NAME", SESSION_COOKIE_NAME)
    response = http_client.post("/api/core/devlogins/admin")
    assert response.status_code == 200
    assert cookie_name in http_client.cookies
    assert "httponly" in response.headers["set-cookie"].lower()
    assert "path=/" in response.headers["set-cookie"].lower()
    authenticated = http_client.get("/api/core/user/info")
    assert authenticated.status_code == 200
    assert authenticated.json()["netid"] == "DEV_ADMIN"
    assert f"{cookie_name}=" in authenticated.request.headers["cookie"]
    logout = http_client.post("/api/core/logout")
    assert logout.status_code == 200
    assert (
        "max-age=0" in logout.headers["set-cookie"].lower()
        or "expires=thu, 01 jan 1970" in logout.headers["set-cookie"].lower()
    )
    assert cookie_name not in http_client.cookies
    anonymous = http_client.get("/api/core/user/info")
    assert anonymous.status_code == 200
    assert anonymous.json().get("netid") != "DEV_ADMIN"
