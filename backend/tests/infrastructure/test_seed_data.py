"""Async seeding keeps conflict checks ahead of writes and closes on failure."""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from scripts import seed_data
from shrunk.settings import load_settings


def test_invalid_config_reports_path_and_fields_without_values(monkeypatch, tmp_path):
    config = tmp_path / "incomplete.env"
    config.write_text("SHRUNK_DB_PORT=private-invalid-value\n")
    monkeypatch.setattr(seed_data, "DEFAULT_CONFIG_FILE", config)
    monkeypatch.setattr(seed_data, "load_settings", lambda _path: load_settings(config))
    monkeypatch.setattr(seed_data, "parse_args", lambda: MagicMock(owner="DEV_ADMIN", dry_run=False, config=None))
    seed = AsyncMock()
    monkeypatch.setattr(seed_data, "seed_database", seed)
    with pytest.raises(SystemExit) as error:
        asyncio.run(seed_data.main())
    message = str(error.value)
    assert str(config) in message
    assert "SHRUNK_DB_HOST" in message
    assert "SHRUNK_DB_PORT" in message
    assert "--config PATH" in message
    assert "private-invalid-value" not in message
    seed.assert_not_awaited()


@pytest.mark.parametrize("failure", [None, "disabled", "urls", "organizations", "write"])
def test_async_seed_safety(monkeypatch, tmp_path, failure):
    config = tmp_path / "seed.env"
    config.write_text(
        "SHRUNK_DB_HOST=127.0.0.1\nSHRUNK_DB_PORT=27017\nSHRUNK_DB_NAME=seed_test\n"
        f"SHRUNK_ENV=development\nSHRUNK_SECRET_KEY=test-only\nSHRUNK_DEV_LOGINS={int(failure != 'disabled')}\n"
    )
    settings = load_settings(config)
    documents = seed_data.build_documents("DEV_ADMIN", datetime.now(timezone.utc))
    client = MagicMock()
    client.admin.command = AsyncMock()
    database = client.__getitem__.return_value
    collections = [
        database.users,
        database.organizations,
        database.urls,
        database.visits,
        database.endpoint_statistics,
        database.link_visitors,
    ]
    for collection in collections:
        collection.find_one = AsyncMock(return_value=None)
        collection.delete_many = AsyncMock()
        collection.update_one = AsyncMock()
        collection.insert_many = AsyncMock()
    database.urls.find.return_value.to_list = AsyncMock(return_value=[{"_id": documents[2][0]["_id"]}])
    constructor = MagicMock()
    constructor.__getitem__.return_value = constructor
    context = constructor.return_value
    context.__aenter__ = AsyncMock(return_value=client)
    context.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(seed_data, "AsyncMongoClient", constructor)
    if failure in ("urls", "organizations"):
        getattr(database, failure).find_one.return_value = {
            "_id": documents[2][0]["_id"],
            "alias": "existing",
            "name": "existing",
        }
    if failure == "write":
        database.urls.insert_many.side_effect = RuntimeError("write failed")
    if failure:
        with pytest.raises(RuntimeError if failure == "write" else SystemExit):
            asyncio.run(seed_data.seed_database(*documents, settings))
    else:
        asyncio.run(seed_data.seed_database(*documents, settings))
        for collection, rows in zip(collections[1:4], (documents[1], documents[2], documents[3])):
            collection.insert_many.assert_awaited_once_with(rows)
        assert database.users.update_one.await_count == len(documents[0])
        assert database.users.update_one.call_args.kwargs == {"upsert": True}
        assert "$setOnInsert" in database.users.update_one.call_args.args[1]
        database.visits.delete_many.assert_awaited_once_with(
            {
                "$or": [{"seed_fixture": seed_data.FIXTURE_ID}, {"link_id": {"$in": [documents[2][0]["_id"]]}}],
            }
        )
        database.link_visitors.delete_many.assert_awaited_once_with({"link_id": {"$in": [documents[2][0]["_id"]]}})
    if failure == "disabled":
        constructor.assert_not_called()
    else:
        context.__aexit__.assert_awaited_once()
    if failure in ("disabled", "urls", "organizations"):
        for collection in collections:
            collection.delete_many.assert_not_awaited()
            collection.update_one.assert_not_awaited()
            collection.insert_many.assert_not_awaited()
