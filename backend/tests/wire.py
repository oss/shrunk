"""Real-HTTP test helpers: a disposable server process and per-test database isolation."""

from contextlib import ExitStack, contextmanager
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time

from dotenv import dotenv_values, set_key
from uuid import uuid4
import httpx
from pymongo import MongoClient
import pytest

BACKEND = Path(__file__).resolve().parents[1]
COLLECTIONS = (
    "github_events",
    "access_requests",
    "endpoint_statistics",
    "grants",
    "organizations",
    "unsafe_links",
    "security_settings",
    "urls",
    "users",
    "visitors",
    "visits",
    "link_visitors",
    "access_tokens",
    "browser_sessions",
    "rate_limits",
    "phishTank",
    "mail_events",
    "tracking_ids",
)
SESSION_COOKIE_NAME = "shrunk_session"


@contextmanager
def mongo_database(test_config):
    options = dict(
        host=test_config["SHRUNK_DB_HOST"],
        port=int(test_config["SHRUNK_DB_PORT"]),
        replicaSet=test_config.get("SHRUNK_REPLICA_SET_NAME") or None,
        serverSelectionTimeoutMS=5000,
    )
    if test_config.get("SHRUNK_DB_USERNAME"):
        options.update(
            username=test_config["SHRUNK_DB_USERNAME"],
            password=test_config["SHRUNK_DB_PASSWORD"],
            authSource=test_config.get("SHRUNK_DB_AUTHSOURCE") or test_config["SHRUNK_DB_NAME"],
        )
    if test_config.get("SHRUNK_DB_CERT"):
        options.update(tls=True, tlsCAFile=test_config["SHRUNK_DB_CERT"])
    with MongoClient(**options) as connection:
        connection.admin.command("ping")
        yield connection[test_config["SHRUNK_DB_NAME"]]


@contextmanager
def isolated(subjects):
    def reset():
        client, db = subjects
        client.cookies.clear()
        for collection in COLLECTIONS:
            db[collection].delete_many({})

    reset()
    try:
        yield subjects
    finally:
        reset()


@contextmanager
def http_server(config_file, log, *, offline=False):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://localhost:{port}/"
    command = [
        sys.executable,
        "-c",
        f"import runpy; runpy.run_path({str(BACKEND / 'tests/wire_server.py')!r}, run_name='__main__')",
        "--config",
        str(config_file),
        "--port",
        str(port),
    ]
    if offline:
        command.append("--offline-integrations")
    with log.open("w") as output:
        process = subprocess.Popen(command, cwd=BACKEND, stdout=output, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 30
            with httpx.Client(base_url=url, timeout=1, trust_env=False) as probe:
                while time.monotonic() < deadline and process.poll() is None:
                    try:
                        if probe.get("/api/core/ready").status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(0.1)
                else:
                    pytest.fail(f"HTTP server failed to become ready; see {log}")
            yield url
        finally:
            process.send_signal(signal.SIGINT)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


@contextmanager
def servers(config_file, directory, **overrides):
    values = dotenv_values(config_file, interpolate=False)
    if not values.get("SHRUNK_DB_NAME", "").endswith("_test"):
        raise pytest.UsageError("E2E tests require a disposable database ending in _test")
    values.update(overrides)
    namespace = uuid4().hex[:12]
    with ExitStack() as stack:
        config = directory / "fastapi.env"
        config.touch(mode=0o600)
        for key, value in values.items():
            if value is not None:
                set_key(str(config), key, value)
        name = f"shrunk_e2e_{namespace}_test"
        set_key(str(config), "SHRUNK_DB_NAME", name)
        db = stack.enter_context(mongo_database({**values, "SHRUNK_DB_NAME": name}))
        stack.callback(db.client.drop_database, name)
        url = stack.enter_context(http_server(config, directory / "fastapi.log", offline=True))
        client = stack.enter_context(httpx.Client(base_url=url, timeout=15, trust_env=False))
        yield (client, db)
