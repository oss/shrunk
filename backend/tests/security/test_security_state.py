"""Security state is shared across async worker connections and survives recreation."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest
from pymongo import AsyncMongoClient
from pymongo.errors import OperationFailure
from shrunk.client import security_async
from shrunk.client.exceptions import LinkIsPendingOrRejected, SecurityServiceUnavailable
from tests.helpers import run_database_operation


def state(db):
    return run_database_operation(db, security_async.get_security_state, db.settings)


def toggle(db):
    return run_database_operation(db, security_async.toggle_security, db.settings)


def evaluate(db, logger):
    return run_database_operation(db, security_async.security_risk_detected, "https://example.com", db.settings, logger)


def test_security_toggle_shared_between_workers(db):
    enabled = db.settings.google_safebrowse_enabled
    assert toggle(db) is not enabled
    expected = not enabled
    assert state(db) == {"_id": "safe_browsing", "enabled": expected, "latest_status": "ON" if expected else "OFF"}
    assert state(db)["enabled"] is expected


def test_security_state_controls_enforcement_after_reconnect(app, db):
    db.db.unsafe_links.insert_one({"long_url": "https://pending.example", "status": "pending"})
    settings = app.state.settings
    assert settings.google_safebrowse_enabled

    async def query():
        async with AsyncMongoClient(**settings.mongo_options()) as connection:
            native = connection[db.db.name]
            assert await security_async.toggle_security(native, settings) is False
            assert (
                await security_async.security_risk_detected(
                    native, "https://pending.example", settings, app.state.logger
                )
                is False
            )
        async with AsyncMongoClient(**settings.mongo_options()) as connection:
            native = connection[db.db.name]
            assert (await security_async.get_security_state(native, settings))["enabled"] is False
            assert await security_async.toggle_security(native, settings) is True
            with pytest.raises(LinkIsPendingOrRejected):
                await security_async.security_risk_detected(
                    native, "https://pending.example", settings, app.state.logger
                )

    asyncio.run(query())


def test_simultaneous_worker_toggles_do_not_lose_changes(db):
    initial = db.settings.google_safebrowse_enabled
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: toggle(db), range(2)))
    assert sorted(results) == [False, True]
    assert state(db)["enabled"] is initial


def test_security_status_keeps_external_failure_policy_and_concurrent_toggle(app, db, monkeypatch):
    monkeypatch.setattr(security_async, "safe_browsing_lookup", lambda *_args: (False, "API request failed"))
    with pytest.raises(SecurityServiceUnavailable):
        evaluate(db, app.state.logger)
    assert state(db)["latest_status"] == "API request failed"
    assert state(db)["enabled"] is True

    def finish_after_toggle(*_args):
        assert toggle(db) is False
        return False, "ON"

    monkeypatch.setattr(security_async, "safe_browsing_lookup", finish_after_toggle)
    assert evaluate(db, app.state.logger) is False
    assert state(db)["latest_status"] == "OFF"


def test_security_database_failure_does_not_disable_enforcement(app, db, monkeypatch):
    lookup = Mock(return_value=(False, "ON"))
    monkeypatch.setattr(security_async, "safe_browsing_lookup", lookup)
    db.db.security_settings.insert_one({"_id": "placeholder", "enabled": False})
    db.db.command({"collMod": "security_settings", "validator": {"enabled": False}})
    try:
        with pytest.raises(OperationFailure):
            evaluate(db, app.state.logger)
        lookup.assert_not_called()
        assert db.db.security_settings.count_documents({"_id": "safe_browsing"}) == 0
    finally:
        db.db.command({"collMod": "security_settings", "validator": {}})


def test_safe_browsing_outage_does_not_create_link(client, db, monkeypatch):
    db.db.security_settings.insert_one({"_id": "safe_browsing", "enabled": True, "latest_status": "ON"})
    monkeypatch.setattr(security_async, "safe_browsing_lookup", lambda *_args: (False, "quota exhausted"))
    assert client.post("/api/core/devlogins/user").status_code == 200
    response = client.post("/api/core/link", json={"long_url": "https://example.com/path"})
    assert response.status_code == 503
    assert response.headers["retry-after"] == "60"
    assert db.db.urls.count_documents({}) == 0
    assert db.db.unsafe_links.count_documents({}) == 0
    assert state(db)["latest_status"] == "quota exhausted"


def test_denied_equivalent_url_survives_migration_and_takes_priority_over_approval(app, db, monkeypatch):
    from shrunk.migrations.canonicalize_reviewed_destinations import upgrade

    denied = "https://EXAMPLE.com:443/path#fragment"
    db.db.unsafe_links.insert_many(
        [{"long_url": denied, "status": "denied"}, {"long_url": "https://example.com/path", "status": "approved"}]
    )
    upgrade(db.db)
    upgrade(db.db)
    assert db.db.unsafe_links.find_one({"long_url": denied})["canonical_url"] == "https://example.com/path"
    lookup = Mock(return_value=(False, "ON"))
    monkeypatch.setattr(security_async, "safe_browsing_lookup", lookup)
    with pytest.raises(LinkIsPendingOrRejected):
        run_database_operation(
            db, security_async.security_risk_detected, "https://example.com/path", db.settings, app.state.logger
        )
    lookup.assert_not_called()
