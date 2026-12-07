"""Public user projections preserve omitted fields and existing raw values."""

from typing import Any
from pydantic import BaseModel


class PublicUserQuery(BaseModel):
    roles: str | None = None
    filter: str | None = None


class PublicUsers(BaseModel):
    users: list[dict[str, Any]]
