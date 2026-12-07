"""FastAPI sessions are issued and cleared; legacy Flask cookies are ignored."""

import pytest

from tests.wire import COLLECTIONS, SESSION_COOKIE_NAME
from tests.wire import servers

PATH = "/api/core/logout"


@pytest.fixture(scope="module")
def logout_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("logout"),
    ) as subjects:
        yield subjects


@pytest.fixture
def subjects(logout_servers):
    client, db = logout_servers
    client.cookies.clear()
    for name in COLLECTIONS:
        db[name].delete_many({})
    return logout_servers


def compare(
    subjects,
    expected,
    *,
    method="POST",
    path=PATH,
    status=200,
    cleared=False,
    actor=None,
):
    responses = [subjects[0].request(method, path)]
    response, (_client, db) = (responses[0], subjects)
    assert response.status_code == status
    if expected is not None:
        assert response.json() == expected
    if cleared:
        cookie = response.headers["set-cookie"].lower()
        assert f"{SESSION_COOKIE_NAME}=" in cookie
        assert "httponly" in cookie
        assert "path=/" in cookie
        assert "max-age=0" in cookie or "expires=thu, 01 jan 1970" in cookie
        assert not _client.cookies.get(SESSION_COOKIE_NAME)
    else:
        assert "set-cookie" not in response.headers
    endpoint = "logout" if status == 200 else "error"
    visit = db.endpoint_statistics.find_one({"endpoint": endpoint, "netid": actor})
    assert visit
    assert visit["count"] >= 1
    return responses


def test_anonymous_and_repeated_logout(subjects):
    compare(subjects, {})
    compare(subjects, {})


@pytest.mark.parametrize(
    ("role", "netid", "expected"),
    [
        ("user", "DEV_USER", {}),
        ("guest", "DEV_GUEST", {}),
        ("facstaff", "DEV_FACSTAFF", {}),
        ("power", "DEV_PWR_USER", {}),
        ("admin", "DEV_ADMIN", {}),
        # Preserve the existing whitelist developer account's Shibboleth redirect.
        ("whitelisted", "DEV_WHITELISTED", {"redirect-to": "/shibboleth/Logout"}),
    ],
)
def test_login_cookie_cleared(subjects, role, netid, expected):
    client, _db = subjects
    assert client.post(f"/api/core/devlogins/{role}").status_code == 200
    compare(subjects, expected, cleared=True, actor=netid)
    client, _db = subjects
    info = client.get("/api/core/user/info")
    assert info.json() == {"netid": "", "privileges": []}
    assert "set-cookie" not in info.headers
    compare(subjects, {})


@pytest.mark.parametrize(
    ("method", "status"),
    [("OPTIONS", 200), ("GET", 405), ("HEAD", 405), ("DELETE", 405)],
)
def test_methods_do_not_clear_cookie(subjects, method, status):
    client, _db = subjects
    assert client.post("/api/core/devlogins/user").status_code == 200
    compare(subjects, None, method=method, status=status, actor="DEV_USER")
    assert all((subjects[0].cookies.get(SESSION_COOKIE_NAME),))


def test_tampered_cookie_and_trailing_slash(subjects):
    client, _db = subjects
    client.cookies.set(SESSION_COOKIE_NAME, "invalid")
    compare(subjects, {})
    compare(subjects, None, path=PATH + "/", status=404)


def test_old_flask_cookie_is_ignored_when_developer_login_is_disabled(config_file, tmp_path):
    target_directory = tmp_path / "disabled"
    target_directory.mkdir()
    with servers(
        config_file,
        target_directory,
        SHRUNK_DEV_LOGINS="0",
    ) as subjects:
        client = subjects[0]
        client.cookies.set("session", "old-flask-cookie")
        response = client.post(PATH)
        assert response.status_code == 200
        assert response.json() == {}
        assert client.get("/api/core/user/info").json() == {"netid": "", "privileges": []}
