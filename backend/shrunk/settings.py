"""Typed backend configuration. Process environment is never a settings source."""

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit
import ipaddress

from dotenv import dotenv_values
from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, DotEnvSettingsSource, SettingsConfigDict

DEFAULT_CONFIG_FILE = Path(__file__).resolve().parents[1] / ".env"


class FileSettingsSource(DotEnvSettingsSource):
    def _read_env_files(self) -> dict[str, str | None]:
        if self.env_file is not None and not isinstance(self.env_file, (str, Path)):
            raise ValueError("Backend configuration must be a single file")
        path = Path(self.env_file) if self.env_file else DEFAULT_CONFIG_FILE
        if not path.is_file():
            raise FileNotFoundError(f"Backend configuration file not found: {path}")
        values = dotenv_values(path, encoding="utf-8", interpolate=False)
        if any(value and "${" in value for value in values.values()):
            raise ValueError("Backend configuration must not contain environment interpolation (${...})")
        return values


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=DEFAULT_CONFIG_FILE,
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
        frozen=True,
        hide_input_in_errors=True,
    )

    db_host: str = Field(alias="SHRUNK_DB_HOST", min_length=1)
    db_port: int = Field(alias="SHRUNK_DB_PORT", ge=1, le=65535)
    db_name: str = Field(alias="SHRUNK_DB_NAME", min_length=1)
    secret_key: SecretStr = Field(alias="SHRUNK_SECRET_KEY", min_length=1)
    db_username: str = Field(default="", alias="SHRUNK_DB_USERNAME")
    db_password: SecretStr = Field(default=SecretStr(""), alias="SHRUNK_DB_PASSWORD")
    db_authsource: str = Field(default="", alias="SHRUNK_DB_AUTHSOURCE")
    replica_set: str = Field(default="", alias="SHRUNK_REPLICA_SET_NAME")
    db_cert: str = Field(default="", alias="SHRUNK_DB_CERT")
    geolite_path: str = Field(default="/usr/share/GeoIP/GeoLite2-City.mmdb", alias="SHRUNK_GEOLITE_PATH")
    log_filename: str = Field(default="", alias="SHRUNK_LOG_FILENAME")
    motd: str | None = Field(default=None, alias="SHRUNK_MOTD")
    dev_logins: bool = Field(default=False, alias="SHRUNK_DEV_LOGINS")
    tracking_pixels_enabled: bool = Field(default=False, alias="SHRUNK_TRACKING_PIXELS_ENABLED")
    domains_enabled: bool = Field(default=False, alias="SHRUNK_DOMAINS_ENABLED")
    google_safebrowse_enabled: bool = Field(default=False, alias="SHRUNK_GOOGLE_SAFEBROWSE_ENABLED")
    google_safebrowse_api_key: SecretStr = Field(default=SecretStr(""), alias="SHRUNK_GOOGLE_SAFEBROWSE_API_KEY")
    outlook_assets_dir: Path = Field(default=Path("/var/www/shrunk/outlook"), alias="SHRUNK_OUTLOOK_ASSETS_DIR")
    outlook_webhook_secret: SecretStr = Field(default=SecretStr(""), alias="GITHUB_OUTLOOK_WEBHOOK_UPDATE_SECRET")
    environment: Literal["production", "development"] = Field(default="production", alias="SHRUNK_ENV")
    testing: bool = Field(default=False, alias="SHRUNK_TESTING")
    ldap_uri: str = Field(default="", alias="SHRUNK_LDAP_URI")
    ldap_bind_dn: str = Field(default="", alias="SHRUNK_LDAP_BIND_DN")
    ldap_cred: SecretStr = Field(default=SecretStr(""), alias="SHRUNK_LDAP_CRED")
    ldap_query_str: str = Field(default="", alias="SHRUNK_LDAP_QUERY_STR")
    ldap_base_dn: str = Field(default="", alias="SHRUNK_LDAP_BASE_DN")
    require_2fa: bool = Field(default=False, alias="SHRUNK_REQUIRE_2FA")
    super_admin: str = Field(default="", alias="SHRUNK_SUPER_ADMIN")
    access_token_lifetime_days: int = Field(default=90, alias="SHRUNK_ACCESS_TOKEN_LIFETIME_DAYS", ge=1, le=90)
    sso_login_url: str = Field(default="/login", alias="SSO_LOGIN_URL")
    sso_proxy_secret: SecretStr = Field(default=SecretStr(""), alias="SHRUNK_SSO_PROXY_SECRET")
    forwarded_allow_ips: str = Field(default="", alias="SHRUNK_FORWARDED_ALLOW_IPS")
    public_origin: str = Field(default="http://localhost", alias="SHRUNK_PUBLIC_ORIGIN")
    allowed_hosts: str = Field(default="", alias="SHRUNK_ALLOWED_HOSTS")
    rate_limit_multiplier: int = Field(default=1, alias="SHRUNK_RATE_LIMIT_MULTIPLIER", ge=1, le=10000)
    debug: bool = Field(default=False, alias="SHRUNK_DEBUG")
    seed_database: bool = Field(default=False, alias="SHRUNK_SEED_DATABASE")
    mail_server: str = Field(default="localhost", alias="MAIL_SERVER")
    mail_port: int = Field(default=25, alias="MAIL_PORT", ge=1, le=65535)
    mail_username: str = Field(default="", alias="MAIL_USERNAME")
    mail_password: SecretStr = Field(default=SecretStr(""), alias="MAIL_PASSWORD")
    mail_use_tls: bool = Field(default=False, alias="MAIL_USE_TLS")
    mail_use_ssl: bool = Field(default=False, alias="MAIL_USE_SSL")
    mail_timeout: float | None = Field(default=10.0, alias="MAIL_TIMEOUT", gt=0)
    mail_suppress_send: bool | None = Field(default=None, alias="MAIL_SUPPRESS_SEND")
    session_cookie_name: str = Field(default="shrunk_session", alias="SESSION_COOKIE_NAME")
    session_cookie_domain: str | None = Field(default=None, alias="SESSION_COOKIE_DOMAIN")
    session_cookie_path: str = Field(default="/", alias="SESSION_COOKIE_PATH")
    session_cookie_secure: bool = Field(default=True, alias="SESSION_COOKIE_SECURE")
    session_cookie_httponly: bool = Field(default=True, alias="SESSION_COOKIE_HTTPONLY")
    session_cookie_samesite: Literal["lax", "strict", "none"] | None = Field(
        default="lax", alias="SESSION_COOKIE_SAMESITE"
    )
    session_lifetime_seconds: int = Field(default=28800, alias="PERMANENT_SESSION_LIFETIME", gt=0, le=28800)
    session_refresh_each_request: bool = Field(default=False, alias="SESSION_REFRESH_EACH_REQUEST")

    @field_validator("public_origin")
    @classmethod
    def normalize_public_origin(cls, value: str) -> str:
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
            or any(character.isspace() for character in value)
        ):
            raise ValueError("Public origin must be an HTTP(S) origin without credentials, path, query or fragment")
        host = parsed.hostname.encode("idna").decode().lower().rstrip(".")
        if ":" in host:
            host = f"[{ipaddress.IPv6Address(host).compressed}]"
        try:
            port = parsed.port
        except ValueError as error:
            raise ValueError("Public origin requires a valid port") from error
        if port == 0:
            raise ValueError("Public origin requires a valid port")
        suffix = f":{port}" if port and port != (443 if parsed.scheme == "https" else 80) else ""
        return f"{parsed.scheme}://{host}{suffix}"

    def trusted_hosts(self) -> set[str]:
        hosts = {urlsplit(self.public_origin).hostname or ""}
        for value in self.allowed_hosts.split(","):
            if value.strip():
                host = value.strip().lower().rstrip(".")
                if any(character in host for character in "/*@?#") or any(character.isspace() for character in host):
                    raise ValueError("Allowed hosts must be explicit hostnames or IP addresses")
                hosts.add(host.encode("idna").decode())
        return hosts

    @field_validator("session_cookie_samesite", mode="before")
    @classmethod
    def normalize_session_cookie_samesite(cls, value: Any) -> Any:
        return value.lower() if isinstance(value, str) and value else value

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: Any,
        env_settings: Any,
        dotenv_settings: Any,
        file_secret_settings: Any,
    ) -> tuple:
        # Only the file and model defaults participate; tests inject a Settings object into the app.
        return (FileSettingsSource(settings_cls, env_file=dotenv_settings.env_file),)

    def trusted_proxies(self) -> str:
        """Peers whose forwarded client/scheme headers Uvicorn honors; loopback only when left unset outside production."""
        return self.forwarded_allow_ips.strip() or "127.0.0.1"

    def validate_startup(self) -> None:
        self.trusted_hosts()
        for peer in self.trusted_proxies().split(","):
            # Uvicorn accepts networks and IP addresses. Wildcards trust unverified clients.
            ipaddress.ip_network(peer.strip(), strict=False)
        if self.session_refresh_each_request:
            raise ValueError("Sessions require an absolute lifetime without refresh")
        if self.environment == "development" or self.testing:
            return
        if not self.forwarded_allow_ips.strip():
            # Behind a proxy in another container, a loopback default makes every client look like the proxy.
            raise ValueError("Production requires SHRUNK_FORWARDED_ALLOW_IPS set to the proxy's source IPs or CIDRs")
        if not self.public_origin.startswith("https://"):
            raise ValueError("Production requires an HTTPS public origin")
        if (
            not self.session_cookie_secure
            or not self.session_cookie_httponly
            or self.session_cookie_samesite != "lax"
            or self.session_cookie_domain
            or self.session_cookie_path != "/"
        ):
            raise ValueError("Production requires Secure, HttpOnly, SameSite=Lax host-only session cookies at /")
        if self.rate_limit_multiplier != 1:
            raise ValueError("Production requires the standard abuse limits")
        if self.dev_logins or self.debug:
            raise ValueError("Production requires dev logins and debug to be disabled")
        secret = self.secret_key.get_secret_value().strip()
        if len(secret.encode()) < 32 or secret.lower() in {
            "something_secret",
            "change_me",
            "changeme",
            "development-only-replace-before-production",
        }:
            raise ValueError("Production requires a generated session secret of at least 32 bytes")

    def mongo_options(self) -> dict[str, Any]:
        options: dict[str, Any] = {
            "host": self.db_host,
            "port": self.db_port,
            "replicaSet": self.replica_set or None,
            "username": self.db_username or None,
            "password": self.db_password.get_secret_value() or None,
            "authSource": self.db_authsource or "admin",
            "tz_aware": True,
        }
        if self.db_cert:
            options.update(tls=True, tlsCertificateKeyFile=self.db_cert)
        return options

    def feature_flags(self) -> dict[str, bool]:
        return {
            "devLogins": self.dev_logins,
            "trackingPixel": self.tracking_pixels_enabled,
            "domains": self.domains_enabled,
            "googleSafeBrowsing": self.google_safebrowse_enabled,
        }


@lru_cache
def load_settings(config_file: str | Path | None = None) -> Settings:
    return Settings(_env_file=config_file or DEFAULT_CONFIG_FILE)  # type: ignore[call-arg]


def get_settings() -> Settings:
    """Load settings from the backend config file."""
    return load_settings()
