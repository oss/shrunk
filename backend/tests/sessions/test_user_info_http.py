"""FastAPI HTTP contract tests against a disposable MongoDB database."""

import time

import pytest

from tests.wire import COLLECTIONS, servers

PATH = "/api/core/user/info"


@pytest.fixture(scope="module")
def user_servers(config_file, tmp_path_factory):
    with servers(
        config_file,
        tmp_path_factory.mktemp("user-info"),
    ) as subjects:
        yield subjects


@pytest.fixture
def subjects(user_servers):
    def reset():
        client, db = user_servers
        client.cookies.clear()
        for name in COLLECTIONS:
            db[name].delete_many({})

    reset()
    try:
        yield user_servers
    finally:
        reset()


def login(subjects, role):
    client, _db = subjects
    response = client.post(f"/api/core/devlogins/{role}")
    assert response.status_code == 200
    assert "httponly" in response.headers["set-cookie"].lower()


def check(subjects, expected, *, method="GET", path=PATH, status=200):
    responses = [subjects[0].request(method, path, headers={"X-Request-ID": "userinfo-parity"})]
    for response in responses:
        assert response.status_code == status
        assert response.headers["x-request-id"] == "userinfo-parity"
        if expected is not None:
            assert response.json() == expected
        # Cookies are accepted without rewriting or refreshing non-permanent sessions.
        assert "set-cookie" not in response.headers
    return responses


def test_anonymous(subjects):
    check(subjects, {"netid": "", "privileges": []})
    _client, db = subjects
    assert db.users.count_documents({}) == 0
    assert db.endpoint_statistics.find_one({"endpoint": "user.get_user_info", "netid": None})["count"] == 1


@pytest.mark.parametrize(
    ("role", "netid", "privilege"),
    [
        ("admin", "DEV_ADMIN", "admin"),
        ("facstaff", "DEV_FACSTAFF", "facstaff"),
        ("user", "DEV_USER", "whitelisted"),
        ("guest", "DEV_GUEST", "guest"),
        ("power", "DEV_PWR_USER", "power_user"),
        ("whitelisted", "DEV_WHITELISTED", "whitelisted"),
    ],
)
def test_roles(subjects, test_config, role, netid, privilege):
    login(subjects, role)
    check(subjects, {"netid": netid, "privileges": [privilege], "motd": test_config.get("SHRUNK_MOTD")})
    _client, db = subjects
    assert db.endpoint_statistics.find_one({"endpoint": "user.get_user_info", "netid": netid})["count"] == 1


def test_roles_are_read_from_database(subjects, test_config):
    login(subjects, "user")
    for roles in (["whitelisted", "power_user"], ["blacklisted"], []):
        _client, db = subjects
        db.users.update_one({"netid": "DEV_USER"}, {"$set": {"roles": [{"role": role} for role in roles]}})
        check(subjects, {"netid": "DEV_USER", "privileges": roles, "motd": test_config.get("SHRUNK_MOTD")})


def test_missing_user(subjects, test_config):
    login(subjects, "user")
    _client, db = subjects
    db.users.delete_one({"netid": "DEV_USER"})
    check(subjects, {"netid": "DEV_USER", "privileges": [], "motd": test_config.get("SHRUNK_MOTD")})


def test_tampered_cookie_and_logout(subjects):
    login(subjects, "user")
    client, _db = subjects
    for cookie in client.cookies.jar:
        cookie.value += "tampered"
    check(subjects, {"netid": "", "privileges": []})
    client, _db = subjects
    client.cookies.clear()
    login(subjects, "admin")
    response = subjects[0].post("/api/core/logout")
    assert response.status_code == 200
    cleared = response.headers["set-cookie"].lower()
    assert "max-age=0" in cleared or "expires=thu, 01 jan 1970" in cleared
    check(subjects, {"netid": "", "privileges": []})


@pytest.mark.parametrize("method", ["HEAD", "OPTIONS", "POST"])
@pytest.mark.parametrize("authenticated", [False, True])
def test_methods(subjects, method, authenticated):
    if authenticated:
        login(subjects, "user")
    responses = check(subjects, None, method=method, status=405 if method == "POST" else 200)
    if method in {"HEAD", "OPTIONS"}:
        assert responses[0].content == b""
    else:
        assert responses[0].json()["error"]["code"] == "METHOD_NOT_ALLOWED"
    endpoint = "error" if method == "POST" else "user.get_user_info"
    _client, db = subjects
    assert (
        db.endpoint_statistics.find_one({"endpoint": endpoint, "netid": "DEV_USER" if authenticated else None})["count"]
        == 1
    )


def test_trailing_slash(subjects):
    responses = check(subjects, None, path=PATH + "/", status=404)
    assert responses[0].json()["error"]["code"] == "NOT_FOUND"


@pytest.mark.parametrize("motd", ["", None])
def test_motd_profiles(config_file, tmp_path, motd):
    with servers(
        config_file,
        tmp_path,
        SHRUNK_MOTD=motd,
    ) as pair:
        login(pair, "user")
        check(pair, {"netid": "DEV_USER", "privileges": ["whitelisted"], "motd": motd})


def test_expired_cookie(config_file, tmp_path):
    with servers(
        config_file,
        tmp_path,
        PERMANENT_SESSION_LIFETIME="1",
    ) as pair:
        login(pair, "user")
        time.sleep(2)
        check(pair, {"netid": "", "privileges": []})
