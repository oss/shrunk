"""Guest role removal and session revocation commit together."""

from datetime import datetime, timedelta, timezone

from pymongo.asynchronous.collection import AsyncCollection
from pymongo.errors import OperationFailure


def test_guest_session_write_failure_rolls_back_role_removal(client, db, monkeypatch):
    assert client.post("/api/core/devlogins/admin").status_code == 200
    db.db.users.insert_one({"netid": "DEV_GUEST_TARGET", "roles": [{"role": "guest"}]})
    db.db.browser_sessions.insert_one(
        {
            "_id": "guest-session",
            "netid": "DEV_GUEST_TARGET",
            "guest_only": True,
            "expires_at": datetime.now(timezone.utc) + timedelta(hours=1),
        }
    )
    original = AsyncCollection.delete_many

    async def fail_session_delete(collection, *args, **kwargs):
        if collection.name == "browser_sessions":
            raise OperationFailure("simulated session deletion failure")
        return await original(collection, *args, **kwargs)

    monkeypatch.setattr(AsyncCollection, "delete_many", fail_session_delete)
    response = client.request("DELETE", "/api/core/user/roles", json={"netid": "DEV_GUEST_TARGET", "role": "guest"})
    assert response.status_code == 500
    assert db.db.users.find_one({"netid": "DEV_GUEST_TARGET"})["roles"] == [{"role": "guest"}]
    assert db.db.browser_sessions.find_one({"_id": "guest-session"}) is not None
