"""Deleting an account revokes its browser sessions atomically."""

from fastapi.testclient import TestClient
import pytest
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.errors import OperationFailure

from shrunk.app import create_app


def test_deleted_account_cookie_cannot_be_reused_after_recreation(client, db):
    with TestClient(create_app(db.settings)) as user:
        assert user.post("/api/core/devlogins/user").status_code == 200
        copied = user.cookies.get(db.settings.session_cookie_name)
        assert client.post("/api/core/devlogins/admin").status_code == 200
        assert client.request("DELETE", "/api/core/user", json={"netid": "DEV_USER"}).status_code == 204
        assert db.db.browser_sessions.count_documents({"netid": "DEV_USER"}) == 0
        db.db.users.insert_one({"netid": "DEV_USER", "roles": [{"role": "whitelisted"}]})
        user.cookies.set(db.settings.session_cookie_name, copied)
        assert user.get("/api/core/link/665300000000000000000001").status_code == 401


def test_missing_account_cannot_use_an_existing_session(client, db):
    assert client.post("/api/core/devlogins/user").status_code == 200
    db.db.users.delete_one({"netid": "DEV_USER"})
    assert client.get("/api/core/link/665300000000000000000001").status_code == 401


def test_blacklisting_revokes_session_even_after_role_is_removed(client, db):
    with TestClient(create_app(db.settings)) as user:
        assert user.post("/api/core/devlogins/user").status_code == 200
        copied = user.cookies.get(db.settings.session_cookie_name)
        assert client.post("/api/core/devlogins/admin").status_code == 200
        body = {"netid": "DEV_USER", "role": "blacklisted"}
        assert client.patch("/api/core/user/roles", json=body).status_code == 204
        assert client.request("DELETE", "/api/core/user/roles", json=body).status_code == 204
        user.cookies.set(db.settings.session_cookie_name, copied)
        assert user.get("/api/core/link/665300000000000000000001").status_code == 401


@pytest.mark.parametrize("action", ["delete", "blacklist"])
def test_session_delete_failure_rolls_back_account_change(client, db, monkeypatch, action):
    assert client.post("/api/core/devlogins/admin").status_code == 200
    db.db.users.insert_one({"netid": "DEV_TARGET", "roles": []})
    db.db.browser_sessions.insert_one({"_id": "target-session", "netid": "DEV_TARGET"})
    original = AsyncCollection.delete_many

    async def fail_session_delete(collection, *args, **kwargs):
        if collection.name == "browser_sessions":
            raise OperationFailure("simulated session deletion failure")
        return await original(collection, *args, **kwargs)

    monkeypatch.setattr(AsyncCollection, "delete_many", fail_session_delete)
    method, path, body = (
        ("DELETE", "/api/core/user", {"netid": "DEV_TARGET"})
        if action == "delete"
        else ("PATCH", "/api/core/user/roles", {"netid": "DEV_TARGET", "role": "blacklisted"})
    )
    assert client.request(method, path, json=body).status_code == 500
    assert db.db.users.find_one({"netid": "DEV_TARGET"})["roles"] == []
    assert db.db.browser_sessions.find_one({"_id": "target-session"}) is not None
