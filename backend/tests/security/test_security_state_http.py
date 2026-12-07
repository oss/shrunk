"""Security status and toggle contracts use the shared corrected baseline."""

import pytest
from tests.wire import isolated
from tests.wire import servers
from tests.sessions.test_identity_routes_http import authenticate, send

PATH = "/api/core/security/status"


@pytest.fixture(scope="module")
def state_servers(config_file, tmp_path_factory, request):
    directory = tmp_path_factory.mktemp("state-servers")
    with servers(config_file, directory) as pair:
        yield pair, directory


@pytest.fixture
def subjects(state_servers):
    with isolated(state_servers[0]) as pair:
        yield pair


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_security_status_permissions(subjects, actor):
    authenticate(subjects, actor)
    status = 401 if actor is None else 200 if actor == "admin" else 403
    send(subjects, "GET", PATH, status)
    _, db = subjects
    assert db.security_settings.count_documents({}) == (actor == "admin")


@pytest.mark.parametrize("state", [None, True, False, "API request failed"])
def test_security_status_values_and_methods(subjects, state):
    if state is not None:
        _, db = subjects
        db.security_settings.insert_one(
            {
                "_id": "safe_browsing",
                "enabled": state is not False,
                "latest_status": state if isinstance(state, str) else "ON" if state else "OFF",
            }
        )
    authenticate(subjects, "admin")
    replies = send(subjects, "GET", PATH + "?ignored=1", 200, content="{")
    assert replies[0].text == (state if isinstance(state, str) else "OFF" if state is False else "ON")
    assert replies[0].headers["content-type"] == "text/html; charset=utf-8"
    before = [list(subjects[1].security_settings.find())]
    send(subjects, "HEAD", PATH, 200)
    send(subjects, "OPTIONS", PATH, 200)
    send(subjects, "PATCH", PATH, 405)
    send(subjects, "GET", PATH + "/", 404)
    assert [list(subjects[1].security_settings.find())] == before


def test_status_is_shared_across_processes_and_survives_restart(subjects, state_servers, tmp_path):
    import httpx
    from tests.wire import http_server

    _, directory = state_servers
    authenticate(subjects, "admin")
    send(subjects, "GET", PATH, 200)
    index, (client, _db) = (0, subjects)
    backend = "fastapi"
    config = directory / f"{backend}.env"
    with http_server(config, tmp_path / f"{backend}-second.log", offline=True) as url:
        with httpx.Client(base_url=url, cookies=client.cookies, trust_env=False) as second:
            response = second.patch("/api/core/security/toggle")
            assert response.status_code == 200
            assert response.json() == {"status": False}
            assert client.get(PATH).text == "OFF"
            assert second.get(PATH).text == "OFF"
    with http_server(config, tmp_path / f"{backend}-restarted.log", offline=True) as url:
        with httpx.Client(base_url=url, cookies=client.cookies, trust_env=False) as restarted:
            response = restarted.get(PATH)
            assert response.status_code == 200
            assert response.text == "OFF"
    send(subjects, "GET", PATH, 200)


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_security_toggle_permissions(subjects, actor):
    authenticate(subjects, actor)
    status = 401 if actor is None else 200 if actor == "admin" else 403
    reply = send(subjects, "PATCH", "/api/core/security/toggle", status, content="{")[0]
    if actor == "admin":
        assert reply.json() == {"status": False}
    _, db = subjects
    assert db.security_settings.count_documents({}) == (actor == "admin")


@pytest.mark.parametrize("initial", [None, True, False])
def test_security_toggle_transitions_and_methods(subjects, initial):
    if initial is not None:
        _, db = subjects
        db.security_settings.insert_one(
            {"_id": "safe_browsing", "enabled": initial, "latest_status": "ON" if initial else "OFF"}
        )
    authenticate(subjects, "admin")
    before = True if initial is None else initial
    path = "/api/core/security/toggle"
    send(subjects, "PATCH", path + "?ignored=1", 200, {"status": not before}, json={"ignored": True})
    reply = send(subjects, "GET", PATH, 200)[0]
    assert reply.text == ("OFF" if before else "ON")
    send(subjects, "PATCH", path, 200, {"status": before})
    _, db = subjects
    assert db.security_settings.find_one({"_id": "safe_browsing"}) == {
        "_id": "safe_browsing",
        "enabled": before,
        "latest_status": "ON" if before else "OFF",
    }
    send(subjects, "OPTIONS", path, 200)
    send(subjects, "GET", path, 405)
    send(subjects, "HEAD", path, 405)
    send(subjects, "POST", path, 405)
    send(subjects, "PATCH", path + "/", 404)


def test_native_toggle_reaches_other_worker_and_restart(subjects, state_servers, tmp_path):
    import httpx
    from tests.wire import http_server

    _, directory = state_servers
    authenticate(subjects, "admin")
    send(subjects, "GET", PATH, 200)
    index, (client, _db) = (0, subjects)
    backend = "fastapi"
    config = directory / f"{backend}.env"
    with http_server(config, tmp_path / f"{backend}-toggle-worker.log", offline=True) as url:
        with httpx.Client(base_url=url, cookies=client.cookies, trust_env=False) as second:
            assert client.patch("/api/core/security/toggle").json() == {"status": False}
            assert second.get(PATH).text == "OFF"
            response = second.patch("/api/core/security/toggle")
            assert response.status_code == 200
            assert response.json() == {"status": True}
            assert client.get(PATH).text == "ON"
    with http_server(config, tmp_path / f"{backend}-after-toggle-restart.log", offline=True) as url:
        with httpx.Client(base_url=url, cookies=client.cookies, trust_env=False) as restarted:
            response = restarted.get(PATH)
            assert response.status_code == 200
            assert response.text == "ON"
    send(subjects, "GET", PATH, 200)


def test_toggle_controls_existing_link_creation_path(subjects):
    authenticate(subjects, "admin")
    unsafe = "http://malware.testing.google.test/testing/malware/toggle"
    send(
        subjects, "POST", "/api/core/link", 403, json={"title": "Unsafe", "long_url": unsafe, "alias": "toggleblocked"}
    )
    send(subjects, "PATCH", "/api/core/security/toggle", 200, {"status": False})
    send(
        subjects,
        "POST",
        "/api/core/link",
        201,
        dynamic_fields=("id",),
        json={"title": "Unsafe", "long_url": unsafe, "alias": "toggleallowed"},
    )
    send(subjects, "PATCH", "/api/core/security/toggle", 200, {"status": True})
    send(
        subjects,
        "POST",
        "/api/core/link",
        403,
        json={"title": "Unsafe", "long_url": unsafe, "alias": "toggleblockedagain"},
    )
    _, db = subjects
    assert db.urls.count_documents({}) == 1
    assert db.urls.find_one()["alias"] == "toggleallowed"
    assert db.unsafe_links.count_documents({"status": "pending"}) == 1
