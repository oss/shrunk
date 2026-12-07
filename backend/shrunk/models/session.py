"""Trusted Shibboleth attributes and the shared admission/managed-role policy."""

from pydantic import BaseModel, ConfigDict, Field

from shrunk.settings import Settings


class SSOAttributes(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")
    netid: str = Field(min_length=1, pattern=r"^[A-Za-z0-9]+$")
    employeeType: str = Field(min_length=1)
    twoFactorAuth: str | None = None

    @property
    def has_two_factor_auth(self) -> bool:
        return (self.twoFactorAuth or "").strip().lower() in {"1", "true"}


def sso_roles(attributes: SSOAttributes, roles: list[str], settings: Settings) -> list[str] | None:
    if settings.require_2fa and not attributes.has_two_factor_auth:
        return None
    super_admin = attributes.netid == settings.super_admin
    if "blacklisted" in roles and not super_admin:
        raise PermissionError("blacklisted")
    managed = []
    if super_admin:
        managed.append("admin")
    if {"FACULTY", "STAFF"}.intersection(attributes.employeeType.split(";")):
        managed.append("facstaff")
    managed.extend(role for role in ("guest", "whitelisted") if role in roles)
    if not managed:
        raise PermissionError("unauthorized")
    return managed
