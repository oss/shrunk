"""Corrected SSO admission and managed-role parity through actual HTTP servers."""

from datetime import datetime

import pytest

from tests.wire import BACKEND, isolated
from tests.wire import servers

KEY = "sso-test-gateway-key"


@pytest.fixture(scope="module")
def sso_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("sso-default"),
        SHRUNK_SSO_PROXY_SECRET=KEY,
        SHRUNK_SUPER_ADMIN="root",
        SHRUNK_REQUIRE_2FA="0",
    ) as subjects:
        yield subjects


@pytest.fixture(scope="module")
def sso_required_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("sso-required-2fa"),
        SHRUNK_SSO_PROXY_SECRET=KEY,
        SHRUNK_SUPER_ADMIN="root",
        SHRUNK_REQUIRE_2FA="1",
    ) as subjects:
        yield subjects


@pytest.mark.parametrize(
    ("netid", "employee_type", "roles", "expected", "managed", "require_2fa", "two_factor"),
    [
        ("staff", "STAFF", [], 302, ["facstaff"], False, None),
        ("faculty", "FACULTY;STUDENT", [], 302, ["facstaff"], False, None),
        ("student", "STUDENT", [], 403, [], False, None),
        ("whitelist", "STUDENT", ["whitelisted"], 302, ["whitelisted"], False, None),
        ("guest", "GUEST", ["guest"], 302, ["guest"], False, None),
        ("power", "STUDENT", ["power_user"], 403, ["power_user"], False, None),
        ("admin", "STUDENT", ["admin"], 403, ["admin"], False, None),
        ("blacklist", "STAFF", ["blacklisted"], 403, ["blacklisted"], False, None),
        ("root", "STUDENT", ["power_user"], 302, ["power_user", "admin"], False, None),
        ("root", "STAFF", [], 302, ["admin", "facstaff"], False, None),
        ("root", "STUDENT", ["blacklisted"], 302, ["blacklisted", "admin"], False, None),
        (
            "existing",
            "STAFF",
            ["whitelisted", "power_user"],
            302,
            ["whitelisted", "power_user", "facstaff"],
            False,
            None,
        ),
        ("former", "STUDENT", ["facstaff"], 403, ["facstaff"], False, None),
        ("staff", "STAFF", [], 302, [], True, None),
        ("staff", "STAFF", [], 302, ["facstaff"], True, "1"),
        ("staff", "STAFF", [], 302, [], True, "0"),
        ("staff", "STAFF", [], 302, [], True, "false"),
        ("staff", "STAFF", [], 302, [], True, "unexpected"),
        ("staff", "STAFF", [], 302, ["facstaff"], True, "true"),
        ("", "STAFF", [], 403, [], False, None),
        ("missingtype", "", [], 403, [], False, None),
        ("bad/netid", "STAFF", [], 403, [], False, None),
    ],
)
def test_sso_admission(
    config_file,
    tmp_path,
    request,
    netid,
    employee_type,
    roles,
    expected,
    managed,
    require_2fa,
    two_factor,
):
    headers = {"X-Shrunk-SSO-Key": KEY, "X-Shrunk-Netid": netid, "X-Shrunk-Employee-Type": employee_type}
    if two_factor is not None:
        headers["X-Shrunk-Two-Factor-Auth"] = two_factor
    with isolated(request.getfixturevalue("sso_required_servers" if require_2fa else "sso_servers")) as subjects:
        _client, db = subjects
        if roles:
            db.users.insert_one(
                {
                    "netid": netid,
                    "date_created": datetime(2026, 1, 1),
                    "roles": [{"role": role, "granted_by": "manual", "comment": "keep"} for role in roles],
                }
            )
        if "guest" in roles:
            db.organizations.insert_one(
                {"name": "Guest admission", "deleted": False, "members": [{"netid": netid, "role": "guest"}]}
            )
        responses = [subjects[0].get("/login", headers=headers)]
        response, (client, db) = (responses[0], subjects)
        assert response.status_code == expected
        user = db.users.find_one({"netid": netid})
        assert ([entry["role"] for entry in user["roles"]] if user else []) == managed
        if expected == 302:
            assert response.headers["location"] == "/app/"
            assert response.headers["content-type"] == "text/html; charset=utf-8"
        if not managed or expected != 302:
            assert "set-cookie" not in response.headers
        else:
            assert "httponly" in response.headers["set-cookie"].lower()
            assert client.get("/api/core/user/info").json()["netid"] == netid
            original = db.users.find_one({"netid": netid})
            assert client.get("/login", headers=headers).status_code == 302
            assert db.users.find_one({"netid": netid}) == original
            for entry in original["roles"]:
                if entry["role"] in roles:
                    assert entry["granted_by"] == "manual"
                    assert entry["comment"] == "keep"


@pytest.mark.parametrize("key", [None, "wrong-key", KEY])
def test_missing_or_untrusted_attributes(config_file, tmp_path, request, key):
    headers = {"X-Shrunk-Netid": "staff", "X-Shrunk-Employee-Type": "STAFF"}
    if key:
        headers["X-Shrunk-SSO-Key"] = key
    with isolated(request.getfixturevalue("sso_servers")) as subjects:
        client, db = subjects
        status = 302 if key == KEY else 403
        assert client.get("/login", headers=headers).status_code == status
        assert db.users.count_documents({}) == (1 if key == KEY else 0)
        for method, expected in [("OPTIONS", 200), ("POST", 405), ("DELETE", 405)]:
            response = client.request(method, "/login")
            assert response.status_code == expected
            assert "set-cookie" not in response.headers
        assert client.get("/login/").status_code == 404


def test_sso_rejects_stale_guest_role_without_active_membership(sso_servers):
    with isolated(sso_servers) as (client, db):
        db.users.insert_one({"netid": "guest", "roles": [{"role": "guest"}]})
        headers = {"X-Shrunk-SSO-Key": KEY, "X-Shrunk-Netid": "guest", "X-Shrunk-Employee-Type": "GUEST"}
        assert client.get("/login", headers=headers).status_code == 403
        assert "set-cookie" not in client.get("/login", headers=headers).headers


@pytest.mark.parametrize(("employee_type", "independent"), [("GUEST", False), ("STAFF", True)])
def test_guest_membership_removal_revokes_only_guest_dependent_sessions(sso_servers, employee_type, independent):
    with isolated(sso_servers) as (client, db):
        db.users.insert_one({"netid": "guest", "roles": [{"role": "guest"}]})
        org_id = db.organizations.insert_one(
            {"name": "Guest admission", "deleted": False, "members": [{"netid": "guest", "role": "guest"}]}
        ).inserted_id
        headers = {"X-Shrunk-SSO-Key": KEY, "X-Shrunk-Netid": "guest", "X-Shrunk-Employee-Type": employee_type}
        assert client.get("/login", headers=headers).status_code == 302
        cookie = client.cookies.get("shrunk_session")
        db.organizations.update_one({"_id": org_id}, {"$set": {"members": []}})
        response = client.get("/api/core/user/info")
        assert response.json()["netid"] == ("guest" if independent else "")
        if not independent:
            db.organizations.update_one({"_id": org_id}, {"$set": {"members": [{"netid": "guest", "role": "guest"}]}})
            client.cookies.set("shrunk_session", cookie)
            assert client.get("/api/core/user/info").json()["netid"] == ""


@pytest.mark.parametrize("delete_org", [False, True])
def test_revoked_guest_cookie_cannot_return_after_membership_restored(sso_servers, delete_org):
    import httpx

    with isolated(sso_servers) as (client, db):
        db.users.insert_one({"netid": "guest", "roles": [{"role": "guest"}]})
        org_id = db.organizations.insert_one(
            {
                "name": "Guest admission",
                "deleted": False,
                "members": [{"netid": "guest", "role": "guest"}, {"netid": "DEV_ADMIN", "role": "admin"}],
            }
        ).inserted_id
        headers = {"X-Shrunk-SSO-Key": KEY, "X-Shrunk-Netid": "guest", "X-Shrunk-Employee-Type": "GUEST"}
        assert client.get("/login", headers=headers).status_code == 302
        cookie = client.cookies.get("shrunk_session")
        with httpx.Client(base_url=client.base_url, trust_env=False) as admin:
            assert admin.post("/api/core/devlogins/admin").status_code == 200
            endpoint = f"/api/core/org/{org_id}" + ("" if delete_org else "/member/guest")
            assert admin.delete(endpoint).status_code == 204
        assert db.browser_sessions.count_documents({"netid": "guest"}) == 0
        db.organizations.update_one(
            {"_id": org_id}, {"$set": {"deleted": False}, "$addToSet": {"members": {"netid": "guest", "role": "guest"}}}
        )
        client.cookies.set("shrunk_session", cookie)
        assert client.get("/api/core/user/info").json()["netid"] == ""


def test_removing_guest_role_revokes_guest_session(sso_servers):
    import httpx

    with isolated(sso_servers) as (client, db):
        db.users.insert_one({"netid": "guest", "roles": [{"role": "guest"}]})
        db.organizations.insert_one(
            {"name": "Guest admission", "deleted": False, "members": [{"netid": "guest", "role": "guest"}]}
        )
        headers = {"X-Shrunk-SSO-Key": KEY, "X-Shrunk-Netid": "guest", "X-Shrunk-Employee-Type": "GUEST"}
        assert client.get("/login", headers=headers).status_code == 302
        cookie = client.cookies.get("shrunk_session")
        with httpx.Client(base_url=client.base_url, trust_env=False) as admin:
            assert admin.post("/api/core/devlogins/admin").status_code == 200
            assert (
                admin.request("DELETE", "/api/core/user/roles", json={"netid": "guest", "role": "guest"}).status_code
                == 204
            )
        assert db.browser_sessions.count_documents({"netid": "guest"}) == 0
        db.users.update_one({"netid": "guest"}, {"$push": {"roles": {"role": "guest"}}})
        client.cookies.set("shrunk_session", cookie)
        assert client.get("/api/core/user/info").json()["netid"] == ""


@pytest.mark.parametrize(("employee_type", "guest"), [("STUDENT", False), ("STUDENT", True), ("STAFF", False)])
def test_whitelist_revocation_rechecks_sso_admission(sso_servers, employee_type, guest):
    import httpx

    with isolated(sso_servers) as (client, db):
        roles = [{"role": "whitelisted"}]
        if guest:
            roles.append({"role": "guest"})
            db.organizations.insert_one(
                {"name": "Guest admission", "deleted": False, "members": [{"netid": "member", "role": "guest"}]}
            )
        db.users.insert_one({"netid": "member", "roles": roles})
        headers = {"X-Shrunk-SSO-Key": KEY, "X-Shrunk-Netid": "member", "X-Shrunk-Employee-Type": employee_type}
        assert client.get("/login", headers=headers).status_code == 302
        assert client.get("/api/core/user/info").json()["netid"] == "member"
        cookie = client.cookies.get("shrunk_session")
        with httpx.Client(base_url=client.base_url, trust_env=False) as admin:
            assert admin.post("/api/core/devlogins/admin").status_code == 200
            assert (
                admin.request(
                    "DELETE", "/api/core/user/roles", json={"netid": "member", "role": "whitelisted"}
                ).status_code
                == 204
            )
        assert client.get("/api/core/user/info").json()["netid"] == (
            "member" if guest or employee_type == "STAFF" else ""
        )
        if guest:
            db.organizations.update_one({"name": "Guest admission"}, {"$set": {"members": []}})
            assert client.get("/api/core/user/info").json()["netid"] == ""
        if employee_type == "STUDENT":
            db.users.update_one({"netid": "member"}, {"$push": {"roles": {"role": "whitelisted"}}})
            client.cookies.set("shrunk_session", cookie)
            assert client.get("/api/core/user/info").json()["netid"] == ""


def test_configured_login_path_and_head(config_file, tmp_path, request):
    with servers(
        config_file,
        tmp_path,
        SHRUNK_SSO_PROXY_SECRET=KEY,
        SSO_LOGIN_URL="/sso-login",
    ) as subjects:
        client, db = subjects
        assert client.get("/login").status_code == 404
        response = client.head(
            "/sso-login",
            headers={"X-Shrunk-SSO-Key": KEY, "X-Shrunk-Netid": "staff", "X-Shrunk-Employee-Type": "STAFF"},
        )
        assert response.status_code == 302
        assert response.content == b""
        assert "set-cookie" in response.headers
        assert db.users.find_one({"netid": "staff"})["roles"][0]["role"] == "facstaff"


def test_concurrent_sso_is_idempotent(config_file, tmp_path, request):
    from concurrent.futures import ThreadPoolExecutor

    headers = {"X-Shrunk-SSO-Key": KEY, "X-Shrunk-Netid": "root", "X-Shrunk-Employee-Type": "STAFF"}
    with isolated(request.getfixturevalue("sso_servers")) as subjects:
        client, db = subjects
        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(lambda _index: client.get("/login", headers=headers), range(8)))
        assert all(response.status_code == 302 for response in responses)
        users = list(db.users.find({"netid": "root"}))
        assert len(users) == 1
        assert [entry["role"] for entry in users[0]["roles"]] == ["admin", "facstaff"]
