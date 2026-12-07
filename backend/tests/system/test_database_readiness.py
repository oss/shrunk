"""FastAPI lifecycle and operational routes against the replica-set test database."""

from fastapi.testclient import TestClient

from shrunk.app import create_app


def test_real_async_mongo_probes_and_endpoint_statistics(app, db):
    candidate = create_app(app.state.settings)
    before = list(db.db.urls.list_indexes())
    with TestClient(candidate) as client:
        assert client.get("/api/core/health").status_code == 200
        assert client.get("/api/core/ready").status_code == 200
        assert db.db.endpoint_statistics.count_documents({}) == 0
        assert list(db.db.urls.list_indexes()) == before
        assert client.get("/api/core/enabled").json() == app.state.settings.feature_flags()
        assert db.db.endpoint_statistics.find_one({"endpoint": "get_features_flag", "netid": None})["count"] == 1
    assert candidate.state.mongo._closed is True


def test_readiness_times_out_when_database_stalls(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from starlette.requests import Request
    from shrunk.api import system

    async def stalled(*_args):
        await asyncio.Event().wait()

    monkeypatch.setattr(system, "READINESS_TIMEOUT_SECONDS", 0.01)
    db = SimpleNamespace(command=AsyncMock(side_effect=stalled))
    request = Request(
        {
            "type": "http",
            "app": SimpleNamespace(state=SimpleNamespace(db=db)),
            "method": "GET",
            "path": "/",
            "headers": [],
            "query_string": b"",
        }
    )
    assert asyncio.run(system.ready(request)).status_code == 503
    db.command.assert_awaited_once_with("hello")


def test_writable_standalone_is_not_ready():
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from shrunk.api import system

    command = AsyncMock(return_value={"isWritablePrimary": True, "logicalSessionTimeoutMinutes": 30})
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(db=SimpleNamespace(command=command))))
    assert asyncio.run(system.ready(request)).status_code == 503
