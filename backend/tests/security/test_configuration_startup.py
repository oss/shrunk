"""Production validation precedes database initialization, migrations and serving."""

from pathlib import Path
from unittest.mock import Mock
import subprocess
import sys
from pydantic import SecretStr, ValidationError
import pytest

from shrunk.app import create_app
from shrunk import migrate, start
from shrunk.settings import Settings


def production(settings, **changes):
    return settings.model_copy(
        update={
            "environment": "production",
            "testing": False,
            "dev_logins": False,
            "debug": False,
            "secret_key": SecretStr("0123456789abcdef" * 4),
            "public_origin": "https://localhost",
            "session_cookie_secure": True,
            "rate_limit_multiplier": 1,
            "forwarded_allow_ips": "10.0.0.0/8",
            **changes,
        }
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"dev_logins": True},
        {"debug": True},
        *(
            {"secret_key": SecretStr(secret)}
            for secret in [
                "",
                "something_secret",
                "short",
                " " * 64,
                " " * 20 + "something_secret" + " " * 20,
                "development-only-replace-before-production",
            ]
        ),
    ],
)
def test_production_rejects_before_any_database_or_migration(shrunk_settings, monkeypatch, changes):
    settings = production(shrunk_settings, **changes)
    mongo = Mock(side_effect=AssertionError("database initialization forbidden"))
    migrations = Mock(side_effect=AssertionError("migration forbidden"))
    monkeypatch.setattr("shrunk.app.AsyncMongoClient", mongo)
    monkeypatch.setattr(migrate, "_make_client", mongo)
    monkeypatch.setattr(start, "run_migrations", migrations)
    monkeypatch.setattr(start, "arguments", lambda: type("Args", (), {"config": "unused"})())
    monkeypatch.setattr(start, "load_settings", lambda _: settings)
    for invoke in [lambda: create_app(settings), lambda: migrate.run_migrations(settings), start.main]:
        with pytest.raises(ValueError, match="Production requires"):
            invoke()
    mongo.assert_not_called()
    migrations.assert_not_called()


def test_production_valid_control_has_no_dev_routes(shrunk_settings):
    app = create_app(production(shrunk_settings))
    assert not any("devlogins" in route.path for route in app.state.contract_routes)


@pytest.mark.parametrize("mode", ["development", "testing"])
def test_local_modes_are_explicit(shrunk_settings, mode):
    settings = production(
        shrunk_settings,
        secret_key=SecretStr("local-test"),
        dev_logins=True,
        environment="development" if mode == "development" else "production",
        testing=mode == "testing",
    )
    assert any("devlogins" in route.path for route in create_app(settings).state.contract_routes)


def test_file_validation_rejects_unknown_mode_and_flags(tmp_path):
    for extra in ["SHRUNK_ENV=prodution", "SHRUNK_DEBUG=unexpected", "SHRUNK_TESTING=unexpected"]:
        config = tmp_path / "invalid.env"
        config.write_text(
            "SHRUNK_DB_HOST=localhost\nSHRUNK_DB_PORT=28456\nSHRUNK_DB_NAME=unused\nSHRUNK_SECRET_KEY=test\n" + extra
        )
        with pytest.raises(ValidationError):
            Settings(_env_file=config)


def test_process_startup_rejects_before_connection(tmp_path):
    config = tmp_path / "unsafe.env"
    config.write_text(
        "SHRUNK_DB_HOST=unreachable.invalid\nSHRUNK_DB_PORT=1\nSHRUNK_DB_NAME=unused\nSHRUNK_SECRET_KEY=short\nSHRUNK_DEV_LOGINS=1\n"
    )
    result = subprocess.run(
        [sys.executable, "-m", "shrunk.start", "--config", str(config)],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode != 0
    assert "Production requires" in result.stderr
    assert "ServerSelection" not in result.stderr


@pytest.mark.parametrize(
    "changes",
    [
        {"session_cookie_secure": False},
        {"session_cookie_httponly": False},
        {"session_cookie_samesite": "strict"},
        {"session_cookie_domain": "example.test"},
        {"session_cookie_path": "/app"},
        {"session_refresh_each_request": True},
        {"public_origin": "http://localhost"},
        {"rate_limit_multiplier": 2},
        {"forwarded_allow_ips": "*"},
        {"forwarded_allow_ips": ""},
    ],
)
def test_production_configuration_rejects_unsafe_overrides(shrunk_settings, changes):
    with pytest.raises(ValueError, match="Production|Sessions|does not appear to be"):
        create_app(production(shrunk_settings, **changes))


@pytest.mark.parametrize("peers", ["127.0.0.1", "127.0.0.1, ::1", "10.0.0.0/8"])
def test_production_accepts_explicit_proxy_peers_including_colocated_loopback(shrunk_settings, peers):
    settings = production(shrunk_settings, forwarded_allow_ips=peers)
    settings.validate_startup()
    assert settings.trusted_proxies() == peers


def test_unset_proxy_peers_default_to_loopback_outside_production(shrunk_settings):
    assert shrunk_settings.model_copy(update={"forwarded_allow_ips": ""}).trusted_proxies() == "127.0.0.1"
