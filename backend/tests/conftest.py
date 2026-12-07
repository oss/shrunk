"""Shared configuration for every backend test.

One ``--config`` file drives both the in-process tests and the real-HTTP tests. Markers come from the fixtures a
test actually uses: ``http`` (starts or targets a server process, so also ``mongo``) and ``mongo`` (needs the
test database). ``-m "not mongo"`` therefore starts neither service.
"""

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Generator

import httpx
import pytest
from dotenv import dotenv_values
from fastapi import FastAPI
from fastapi.testclient import TestClient

from shrunk.app import create_app
from shrunk import settings
from pymongo import MongoClient
from pymongo.database import Database
from shrunk.database import ensure_indexes
from tests.wire import COLLECTIONS, SESSION_COOKIE_NAME, http_server, mongo_database

HTTP_FIXTURES = {"config_file", "base_url"}
MONGO_FIXTURES = {"db", "database"}


@dataclass
class DatabaseFixture:
    db: Database[dict[str, Any]]
    settings: settings.Settings
    logger: logging.Logger


def pytest_addoption(parser: Any) -> None:
    parser.addoption("--outlook-mounted-root", help="Empty disposable mounted asset root for container regression")
    parser.addoption("--config", help="Backend dotenv config file; its database name must end in _test")
    parser.addoption("--offline-integrations", action="store_true", help="Use deterministic external-service responses")
    parser.addoption("--http-url", help="Existing HTTP server using the same --config (otherwise launch locally)")


def pytest_configure(config: Any) -> None:
    if config.getoption("--config"):
        settings.DEFAULT_CONFIG_FILE = Path(config.getoption("--config")).resolve()
        settings.load_settings.cache_clear()


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        # Parametrize argument names also appear in fixturenames; only real fixtures decide the markers.
        callspec = getattr(item, "callspec", None)
        fixtures = set(getattr(item, "fixturenames", ())) - set(callspec.params if callspec else ())
        http = bool(fixtures & HTTP_FIXTURES)
        if http:
            item.add_marker(pytest.mark.http)
        if http or fixtures & MONGO_FIXTURES:
            item.add_marker(pytest.mark.mongo)
        if "system" in item.path.parts:
            item.add_marker(pytest.mark.system)


@pytest.fixture(scope="session")
def shrunk_settings() -> settings.Settings:
    return settings.load_settings()


@pytest.fixture
def logger() -> logging.Logger:
    return logging.getLogger("shrunk.test")


@pytest.fixture(scope="session")
def app(shrunk_settings: settings.Settings) -> FastAPI:
    return create_app(shrunk_settings)


@pytest.fixture
def db(shrunk_settings: settings.Settings, logger: logging.Logger) -> Generator[DatabaseFixture, None, None]:
    if not shrunk_settings.db_name.endswith("_test"):
        raise pytest.UsageError("Database tests require a disposable database name ending in _test")
    with MongoClient(**shrunk_settings.mongo_options()) as connection:
        database = connection[shrunk_settings.db_name]
        ensure_indexes(database)

        def reset() -> None:
            for collection in database.list_collection_names():
                if not collection.startswith("system."):
                    database[collection].delete_many({})

        reset()
        try:
            yield DatabaseFixture(database, shrunk_settings, logger)
        finally:
            reset()


@pytest.fixture
def client(app: FastAPI, db: DatabaseFixture) -> Generator[TestClient, None, None]:
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000)) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def offline_integrations(request: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    if not request.config.getoption("--offline-integrations"):
        return
    from tests.wire_server import offline_integrations as patch_integrations

    patch_integrations(patch=monkeypatch.setattr)


@pytest.fixture(scope="session")
def config_file(request: Any) -> Path:
    value = request.config.getoption("--config")
    if not value:
        raise pytest.UsageError("HTTP tests need --config pointing to a disposable test database")
    return Path(value).resolve()


@pytest.fixture(scope="session")
def test_config(config_file: Path) -> dict[str, str | None]:
    values = dotenv_values(config_file, interpolate=False)
    if not (values.get("SHRUNK_DB_NAME") or "").endswith("_test"):
        raise pytest.UsageError("HTTP tests require SHRUNK_DB_NAME ending in _test; never use a production config")
    if values.get("SESSION_COOKIE_NAME", SESSION_COOKIE_NAME) != SESSION_COOKIE_NAME:
        raise pytest.UsageError(f"HTTP tests require SESSION_COOKIE_NAME={SESSION_COOKIE_NAME}")
    return values


@pytest.fixture(scope="session")
def database(test_config: dict[str, str | None]) -> Generator[Database[dict[str, Any]], None, None]:
    with mongo_database(test_config) as connection:
        yield connection


@pytest.fixture(scope="session")
def base_url(
    request: Any, config_file: Path, database: Database[dict[str, Any]], tmp_path_factory: Any
) -> Generator[str, None, None]:
    existing = request.config.getoption("--http-url")
    if existing:
        yield existing.rstrip("/") + "/"
        return
    log = tmp_path_factory.mktemp("http-server") / "server.log"
    with http_server(config_file, log, offline=request.config.getoption("--offline-integrations")) as url:
        yield url


@pytest.fixture
def http_client(base_url: str, database: Database[dict[str, Any]]) -> Generator[httpx.Client, None, None]:
    def reset() -> None:
        for name in COLLECTIONS:
            database[name].delete_many({})

    reset()
    try:
        with httpx.Client(base_url=base_url, timeout=15, follow_redirects=False, trust_env=False) as connection:
            yield connection
    finally:
        reset()
