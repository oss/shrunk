"""Security review response contracts."""

from typing import Any
from pydantic import BaseModel, Field
from shrunk.models.org import MongoId


class PendingLinks(BaseModel):
    pendingLinks: list[dict[str, Any]]


class PendingLinkCount(BaseModel):
    pending_links_count: int


class LinkSecurityStatus(BaseModel):
    title: str
    status: str


class SecurityToggle(BaseModel):
    status: bool


class SecurityDetection(BaseModel):
    detected: bool


class ApprovedLink(BaseModel):
    id: MongoId = Field(alias="_id")
