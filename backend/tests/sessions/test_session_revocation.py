"""A copied browser cookie cannot be replayed after logout."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from fastapi.testclient import TestClient
import shrunk.app as application
from shrunk.settings import Settings


def test_logout_revokes_copied_cookie(tmp_path, monkeypatch):
    config = tmp_path / "config.env"
    config.write_text(
        "SHRUNK_ENV=development\nSESSION_COOKIE_SECURE=0\nSHRUNK_ALLOWED_HOSTS=testserver\nSHRUNK_DB_HOST=localhost\nSHRUNK_DB_PORT=27017\nSHRUNK_DB_NAME=unit_test\nSHRUNK_SECRET_KEY=test-secret\nSHRUNK_DEV_LOGINS=1\n"
    )
    monkeypatch.setattr(application, "consume_limit", AsyncMock(return_value=0))
    settings = Settings(_env_file=config)
    records = {}

    async def insert(document):
        records[document["_id"]] = document

    async def find(query):
        record = records.get(query["_id"])
        return (
            record
            if record and record["netid"] == query["netid"] and record["expires_at"] > query["expires_at"]["$gt"]
            else None
        )

    async def delete(query):
        records.pop(query["_id"], None)

    sessions = SimpleNamespace(
        insert_one=AsyncMock(side_effect=insert),
        find_one=AsyncMock(side_effect=find),
        delete_one=AsyncMock(side_effect=delete),
    )
    users = SimpleNamespace(find_one=AsyncMock(return_value={"netid": "DEV_USER", "roles": [{"role": "whitelisted"}]}))
    stats = SimpleNamespace(find_one_and_update=AsyncMock())
    database = SimpleNamespace(users=users, browser_sessions=sessions, endpoint_statistics=stats)

    class Mongo:
        def __init__(self, **_kwargs):
            pass

        def __getitem__(self, _name):
            return database

        close = AsyncMock()

    monkeypatch.setattr(application, "AsyncMongoClient", Mongo)
    with TestClient(application.create_app(settings)) as client:
        assert client.post("/api/core/devlogins/user").status_code == 200
        copied = client.cookies.get(settings.session_cookie_name)
        assert copied
        assert records
        session_id = next(iter(records))
        records[session_id]["expires_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)
        assert client.get("/api/core/user/info").json()["netid"] == ""
        assert client.post("/api/core/devlogins/user").status_code == 200
        copied = client.cookies.get(settings.session_cookie_name)
        assert client.post("/api/core/logout").status_code == 200
        assert len(records) == 1  # The expired record is removed by MongoDB's TTL index.
        client.cookies.set(settings.session_cookie_name, copied)
        assert client.get("/api/core/user/info").json()["netid"] == ""
        assert len(records) == 1
