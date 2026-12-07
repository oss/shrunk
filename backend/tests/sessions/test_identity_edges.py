"""Identity and SSO boundary regressions."""

from concurrent.futures import ThreadPoolExecutor
import json

import pytest
from pydantic import SecretStr

from shrunk.client.exceptions import InvalidEntity
from shrunk.client.users_async import initialize_user, reconcile_sso_roles
from shrunk.client.users import user_document, format_position_info
from tests.helpers import run_database_operation
from shrunk.util import ldap


@pytest.mark.parametrize("roles", ["invalid-role", ["facstaff", "invalid-role"], [1], None])
def test_invalid_initial_roles_never_written(db, roles):
    with pytest.raises(InvalidEntity):
        run_database_operation(db, initialize_user, "DEV_INVALID", roles)
    assert db.db.users.count_documents({"netid": "DEV_INVALID"}) == 0


def test_sso_reconciles_idempotently_and_preserves_manual_roles(app, client, db, monkeypatch):
    db.db.users.insert_one(user_document("existing", ["whitelisted", "power_user"]))
    key = "identity-edge-test-key"
    monkeypatch.setattr(
        app.state, "settings", app.state.settings.model_copy(update={"sso_proxy_secret": SecretStr(key)})
    )
    headers = {"X-Shrunk-SSO-Key": key, "X-Shrunk-Netid": "existing", "X-Shrunk-Employee-Type": "STAFF;FACULTY"}
    assert client.get("/login", headers=headers, follow_redirects=False).status_code == 302
    original = db.db.users.find_one({"netid": "existing"})
    assert [role["role"] for role in original["roles"]] == ["whitelisted", "power_user", "facstaff"]
    assert client.get("/login", headers=headers, follow_redirects=False).status_code == 302
    assert db.db.users.find_one({"netid": "existing"}) == original
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _i: run_database_operation(db, reconcile_sso_roles, "existing", ["facstaff"]), range(8)))
    assert db.db.users.find_one({"netid": "existing"}) == original


@pytest.mark.parametrize(
    "attributes", [{}, {"SHIB_UID_1": "existing"}, {"SHIB_UID_1": "bad/netid", "SHIB_UID_3": "STAFF"}]
)
def test_sso_invalid_attributes_rejected(app, client, db, monkeypatch, attributes):
    key = "identity-edge-test-key"
    monkeypatch.setattr(
        app.state, "settings", app.state.settings.model_copy(update={"sso_proxy_secret": SecretStr(key)})
    )
    headers = {"X-Shrunk-SSO-Key": key}
    headers.update({"X-Shrunk-Netid": attributes["SHIB_UID_1"]} if "SHIB_UID_1" in attributes else {})
    headers.update({"X-Shrunk-Employee-Type": attributes["SHIB_UID_3"]} if "SHIB_UID_3" in attributes else {})
    response = client.get("/login", headers=headers, follow_redirects=False)
    assert response.status_code == 403
    assert db.db.users.count_documents({}) == 0
    assert "Set-Cookie" not in response.headers


def test_empty_ldap_result_has_safe_fallback(db, monkeypatch):
    monkeypatch.setattr(ldap, "_query_netid", lambda *_args, **_kwargs: [])
    assert ldap.query_position_info("missing") == {}
    assert format_position_info(ldap.query_position_info("missing")) == {
        "titles": ["LDAP queries disabled"],
        "departments": ["LDAP queries disabled"],
        "employmentTypes": ["LDAP queries disabled"],
    }


@pytest.mark.parametrize("path", ["/api/core/user", "/api/core/user/roles", "/api/core/user/all"])
@pytest.mark.parametrize("body", [None, [], "wrong object"])
def test_user_object_boundaries_return_400(client, db, path, body):
    assert client.post("/api/core/devlogins/admin").status_code == 200
    method = "PATCH" if path.endswith("roles") else "POST"
    response = client.request(method, path, content=json.dumps(body), headers={"Content-Type": "application/json"})
    assert response.status_code == 400


@pytest.mark.parametrize("value", ["BAD!", "74======"])
def test_bad_base32_paths_are_not_routes(client, value):
    response = client.get(f"/api/core/user/{value}/valid")
    assert response.status_code == 404


@pytest.mark.parametrize("revoked", ["whitelisted", "guest"])
def test_sso_login_never_restores_overlapping_admin_revocation(app, client, db, monkeypatch, revoked):
    import shrunk.models.session as session_models

    db.db.users.insert_one(user_document("existing", [revoked]))
    if revoked == "guest":
        db.db.organizations.insert_one(
            {"name": "o", "members": [{"netid": "existing", "role": "guest"}], "deleted": False}
        )
    key = "identity-edge-test-key"
    monkeypatch.setattr(
        app.state, "settings", app.state.settings.model_copy(update={"sso_proxy_secret": SecretStr(key)})
    )
    original = session_models.sso_roles

    def revoke_after_read(*args):
        db.db.users.update_one({"netid": "existing"}, {"$pull": {"roles": {"role": revoked}}})
        return original(*args)

    monkeypatch.setattr(session_models, "sso_roles", revoke_after_read)
    headers = {"X-Shrunk-SSO-Key": key, "X-Shrunk-Netid": "existing", "X-Shrunk-Employee-Type": "STAFF"}
    assert client.get("/login", headers=headers, follow_redirects=False).status_code == 302
    assert [role["role"] for role in db.db.users.find_one({"netid": "existing"})["roles"]] == ["facstaff"]
