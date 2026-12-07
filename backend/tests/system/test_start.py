"""Exercise the production supervisor and its file-configured worker factory."""

import socket
import subprocess
import time
from unittest.mock import MagicMock

import httpx
import pytest

from shrunk import start
from shrunk.settings import load_settings


@pytest.mark.parametrize("debug", [False, True])
def test_server_migrates_and_seeds_before_uvicorn(monkeypatch, debug):
    settings = load_settings().model_copy(update={"debug": debug, "seed_database": True})
    monkeypatch.setattr(start, "load_settings", lambda _path: settings)
    monkeypatch.setattr(start.sys, "argv", ["shrunk.start", "--config", "/config/backend.env"])
    events = []
    monkeypatch.setattr(start, "run_migrations", lambda value: events.append(("migrate", value)))
    seed = MagicMock(side_effect=lambda *_args, **_kwargs: events.append(("seed", settings)))
    monkeypatch.setattr(start.subprocess, "run", seed)
    serve = MagicMock(side_effect=lambda *_args, **_kwargs: events.append(("serve", settings)))
    monkeypatch.setattr(start.uvicorn, "run", serve)
    start.main()
    assert [event for event, _settings in events] == ["migrate", "seed", "serve"]
    assert events[0][1] is settings
    assert seed.call_args.args[0][-2:] == ["--config", "/config/backend.env"]
    options = serve.call_args.kwargs
    assert serve.call_args.args == ("shrunk.start:worker_app",)
    assert options["factory"] is True
    assert options["port"] == 3050
    assert options["workers"] == (1 if debug else 4)
    assert options["reload"] is debug
    assert options["access_log"] is False
    assert options["forwarded_allow_ips"] == settings.trusted_proxies()


def test_startup_migration_failure_is_fatal(monkeypatch):
    monkeypatch.setattr(start.sys, "argv", ["shrunk.start"])
    monkeypatch.setattr(start, "run_migrations", MagicMock(side_effect=RuntimeError("migration failed")))
    serve = MagicMock()
    monkeypatch.setattr(start.uvicorn, "run", serve)
    with pytest.raises(RuntimeError, match="migration failed"):
        start.main()
    serve.assert_not_called()


def test_worker_factory_preserves_explicit_file(monkeypatch, tmp_path):
    config = tmp_path / "worker's config.env"
    config.write_text(
        "SHRUNK_DB_HOST=127.0.0.1\nSHRUNK_DB_PORT=27017\nSHRUNK_DB_NAME=worker_test\n"
        "SHRUNK_ENV=development\nSHRUNK_SECRET_KEY=test-signing-key\nSHRUNK_MOTD=worker config\n"
    )
    monkeypatch.setattr(start.sys, "argv", ["shrunk.start", "--config", str(config)])
    assert start.worker_app().state.settings.motd == "worker config"


def test_production_workers_serve_explicit_file(config_file, tmp_path):
    # Starts the real server process on the disposable MongoDB from --config.
    config = tmp_path / "production worker's config.env"
    config.write_text(config_file.read_text() + "\nSHRUNK_DEBUG=0\nSHRUNK_SEED_DATABASE=0\n")
    with socket.socket() as sock:
        # Fail fast if something listens on 3050; like Uvicorn, ignore TIME_WAIT left by an earlier server test.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 3050))
    log = tmp_path / "uvicorn.log"
    with log.open("w") as output:
        process = subprocess.Popen(
            [start.sys.executable, "-m", "shrunk.start", "--config", str(config)],
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        try:
            with httpx.Client(base_url="http://127.0.0.1:3050", timeout=1, trust_env=False) as client:
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline and process.poll() is None:
                    try:
                        response = client.get("/api/core/ready")
                        if response.status_code == 200 and log.read_text().count("Started server process") == 4:
                            assert response.json() == {}
                            assert client.get("/api/core/health").json() == {}
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(0.1)
                else:
                    pytest.fail(f"Uvicorn workers did not become ready: {log.read_text()}")
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
