"""Security diagnostics retain Safe Browsing and review-state behavior."""

import base64
import pytest
from tests.wire import BACKEND, isolated
from tests.wire import servers
from tests.sessions.test_identity_routes_http import authenticate, send

SAFE = "https://example.com/path"
UNSAFE = "http://malware.testing.google.test/testing/malware/lookup"


def path(url):
    return "/api/core/security/security_test/" + base64.b32encode(url.encode()).decode()


@pytest.fixture(scope="module")
def lookup_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("lookup-servers"),
    ) as pair:
        yield pair


@pytest.fixture
def subjects(lookup_servers):
    with isolated(lookup_servers) as pair:
        yield pair


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_security_lookup_permissions(subjects, actor):
    authenticate(subjects, actor)
    send(subjects, "GET", path(SAFE), 401 if actor is None else 200 if actor == "admin" else 403)


@pytest.mark.parametrize("kind", ["safe", "unsafe", "approved", "pending", "denied", "off", "deleted"])
def test_security_lookup_results(subjects, kind):
    authenticate(subjects, "admin")
    url = SAFE if kind == "safe" else UNSAFE
    _, db = subjects
    if kind in ("approved", "pending", "denied", "deleted"):
        db.unsafe_links.insert_one({"long_url": url, "status": kind})
    elif kind == "off":
        db.security_settings.insert_one({"_id": "safe_browsing", "enabled": False, "latest_status": "OFF"})
    status = 500 if kind in ("pending", "denied") else 200
    expected = None if status == 500 else {"detected": kind in ("unsafe", "deleted")}
    send(subjects, "GET", path(url) + "?ignored=1", status, expected, content="{")
    send(subjects, "HEAD", path(url), status)
    send(subjects, "OPTIONS", path(url), 200)
    send(subjects, "POST", path(url), 405)
    send(subjects, "GET", "/api/core/security/security_test/INVALID", 404)
    _, db = subjects
    assert db.urls.count_documents({}) == 0
    assert db.unsafe_links.count_documents({}) == (kind in ("approved", "pending", "denied", "deleted"))
