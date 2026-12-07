from pathlib import Path

import pytest
from pydantic import ValidationError

from shrunk.settings import Settings, load_settings


def config_file(tmp_path: Path, extra: str = "") -> Path:
    path = tmp_path / ".env"
    path.write_text(
        "SHRUNK_DB_HOST=localhost\nSHRUNK_DB_PORT=27017\nSHRUNK_DB_NAME=test\nSHRUNK_SECRET_KEY=test-key\n" + extra,
        encoding="utf-8",
    )
    return path


def test_file_is_only_source(tmp_path, monkeypatch):
    path = config_file(tmp_path, "SHRUNK_DEV_LOGINS=1\nSHRUNK_MOTD=café\nFRONTEND_ONLY=ignored\n")
    monkeypatch.setenv("SHRUNK_DB_NAME", "wrong-database")
    monkeypatch.setenv("SHRUNK_DEV_LOGINS", "0")
    monkeypatch.setenv("SHRUNK_SUPER_ADMIN", "environment-admin")
    settings = Settings(_env_file=path, SHRUNK_DB_NAME="also-ignored")
    assert settings.db_name == "test"
    assert settings.dev_logins is True
    assert settings.super_admin == ""
    assert settings.motd == "café"
    assert "test-key" not in repr(settings)


def test_defaults_do_not_depend_on_working_directory(tmp_path, monkeypatch):
    from shrunk import settings

    path = config_file(tmp_path)
    monkeypatch.setattr(settings, "DEFAULT_CONFIG_FILE", path)
    monkeypatch.chdir(tmp_path.parent)
    load_settings.cache_clear()
    assert load_settings().db_name == "test"
    load_settings.cache_clear()


def test_missing_or_invalid_configuration(tmp_path, monkeypatch):
    with pytest.raises(FileNotFoundError):
        Settings(_env_file=tmp_path / "missing.env")
    path = tmp_path / ".env"
    path.write_text("SHRUNK_DB_HOST=localhost\nSHRUNK_DB_PORT=not-a-port\n")
    monkeypatch.setenv("SHRUNK_SECRET_KEY", "cannot-fill-missing-key")
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=path)
    assert "SHRUNK_SECRET_KEY" in str(error.value)
    assert "input_value" not in str(error.value)


def test_blank_optional_values_and_flags(tmp_path):
    settings = Settings(
        _env_file=config_file(
            tmp_path,
            "SHRUNK_DB_USERNAME=\nSHRUNK_DB_PASSWORD=\n"
            "SHRUNK_DB_CERT=\nSHRUNK_REPLICA_SET_NAME=\nSHRUNK_MOTD=\n"
            "SHRUNK_TRACKING_PIXELS_ENABLED=0\nSHRUNK_HELP_DESK_ENABLED=1\n",
        )
    )
    options = settings.mongo_options()
    assert options["username"] is None
    assert options["password"] is None
    assert options["replicaSet"] is None
    assert options["authSource"] == "admin"
    assert "tls" not in options
    assert settings.motd == ""
    assert not settings.tracking_pixels_enabled
    assert "helpDesk" not in settings.feature_flags()


def test_environment_interpolation_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("HOST_FROM_PROCESS", "external")
    with pytest.raises(ValueError, match="interpolation"):
        Settings(_env_file=config_file(tmp_path, "SHRUNK_DB_HOST=${HOST_FROM_PROCESS}\n"))


def test_tls_connection_settings(tmp_path):
    settings = Settings(
        _env_file=config_file(
            tmp_path, "SHRUNK_DB_CERT=/cert.pem\nSHRUNK_DB_AUTHSOURCE=users\nSHRUNK_REPLICA_SET_NAME=rs0\n"
        )
    )
    assert settings.mongo_options()["tlsCertificateKeyFile"] == "/cert.pem"
    assert settings.mongo_options()["tls"] is True
    assert settings.mongo_options()["authSource"] == "users"
    assert settings.mongo_options()["replicaSet"] == "rs0"


@pytest.mark.parametrize("days", [1, 90])
def test_access_token_lifetime_limits(tmp_path, days):
    settings = Settings(_env_file=config_file(tmp_path, f"SHRUNK_ACCESS_TOKEN_LIFETIME_DAYS={days}\n"))
    assert settings.access_token_lifetime_days == days


@pytest.mark.parametrize("days", [0, 91, "invalid"])
def test_invalid_access_token_lifetime(tmp_path, days):
    with pytest.raises(ValidationError):
        Settings(_env_file=config_file(tmp_path, f"SHRUNK_ACCESS_TOKEN_LIFETIME_DAYS={days}\n"))


def test_smtp_timeout_is_finite_by_default(tmp_path):
    assert Settings(_env_file=config_file(tmp_path)).mail_timeout == 10.0
