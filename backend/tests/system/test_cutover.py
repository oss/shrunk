"""FastAPI state and session continuity across production startup and restart."""

from contextlib import contextmanager
from pathlib import Path
import signal
import subprocess
import sys
import time
from uuid import uuid4

from argon2 import PasswordHasher
from dotenv import dotenv_values, set_key
import httpx
import pytest

from tests.wire import BACKEND, http_server, mongo_database
from tests.organizations.test_token_routes import SECRET, TOKEN, seed_token


@contextmanager
def production_server(config, log):
    with log.open("w") as output:
        process = subprocess.Popen(
            [sys.executable, "-m", "shrunk.start", "--config", str(config)],
            cwd=BACKEND,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        try:
            with httpx.Client(base_url="http://localhost:3050", timeout=1, trust_env=False) as client:
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline and process.poll() is None:
                    try:
                        if client.get("/api/core/ready").status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(0.1)
                else:
                    pytest.fail(f"Production startup failed: {log.read_text()}")
            yield "http://localhost:3050"
        finally:
            process.send_signal(signal.SIGINT)
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def test_tokens_and_writes_survive_restart_and_old_flask_sessions_are_ignored(config_file, tmp_path):
    values = dotenv_values(config_file, interpolate=False)
    assert values["SHRUNK_DB_NAME"].endswith("_test")
    name = f"shrunk_cutover_{uuid4().hex[:12]}_test"
    config = tmp_path / "cutover.env"
    config.touch(mode=0o600)
    values.update(
        SHRUNK_DB_NAME=name,
        SHRUNK_SEED_DATABASE="0",
        SHRUNK_GOOGLE_SAFEBROWSE_ENABLED="0",
        SHRUNK_DEV_LOGINS="1",
    )
    for key, value in values.items():
        if value is not None:
            set_key(str(config), key, value)
    with mongo_database(values) as db:
        try:
            with httpx.Client(timeout=15, trust_env=False) as client:
                with http_server(config, tmp_path / "before.log", offline=True) as url:
                    assert client.post(url + "api/core/devlogins/admin").status_code == 200
                    seed_token((client, db), PasswordHasher().hash(SECRET), owner={"type": "netid", "_id": "DEV_ADMIN"})
                    headers = {"Authorization": f"Bearer {TOKEN}"}
                    original = client.get(url + "api/v1/users", headers=headers)
                    assert original.status_code == 200
                with production_server(config, tmp_path / "production.log") as url:
                    client.cookies.clear()
                    client.cookies.set("session", "old-flask-cookie")
                    assert client.get(url + "/api/core/user/info").json().get("netid") != "DEV_ADMIN"
                    assert client.post(url + "/api/core/devlogins/admin").status_code == 200
                    for _ in range(12):
                        # New connections are distributed across production workers.
                        assert (
                            client.get(url + "/api/core/user/info", headers={"Connection": "close"}).json()["netid"]
                            == "DEV_ADMIN"
                        )
                    assert client.get(url + "/api/v1/users", headers=headers).json() == original.json()
                    created = client.post(url + "/api/core/link", json={"long_url": "https://example.com"})
                    assert created.status_code == 201
                    link = created.json()
                    assert client.post(url + "/api/core/devlogins/power").status_code == 200
                with http_server(config, tmp_path / "restart.log", offline=True) as url:
                    assert client.get(url + "api/core/user/info").json()["netid"] == "DEV_PWR_USER"
                    assert client.get(url + link["alias"]).headers["location"] == "https://example.com"
                    assert client.get(url + "api/v1/users", headers=headers).status_code == 200
                    assert db.urls.count_documents({}) == 1
        finally:
            db.client.drop_database(name)
