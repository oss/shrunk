"""Public link wire fields retain the v1 names and nullable values."""

from datetime import datetime
from typing import Any, Annotated
from pydantic import BaseModel, ConfigDict, Field
from shrunk.models.org import MongoId


class PublicLink(BaseModel):
    id: MongoId = Field(alias="_id")
    title: str | None
    long_url: str | None
    owner: dict[str, Any]
    created_time: datetime | None
    expiration_time: datetime | None
    domain: str | None
    alias: str | None
    deleted: bool | None
    deletion_info: dict[str, Any]
    editors: list[dict[str, Any]] | None
    viewers: list[dict[str, Any]] | None
    is_tracking_pixel_link: bool


class PublicLinks(BaseModel):
    links: list[PublicLink]


class PublicLinkCounts(PublicLink):
    visits: int | None
    unique_visits: int | None


class PublicCreateLink(BaseModel):
    title: str | None = None
    long_url: str | None = None
    alias: str | None = None
    expiration_time: str | None = None
    organization_id: str | None = None
    owner_netid: str | None = None
    check_existing: bool | None = None


class PublicLinkCreated(BaseModel):
    id: MongoId
    alias: str
    link: str | None = None


CREATE_LINK_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "title": {"type": "string", "minLength": 1},
        "long_url": {"type": "string", "minLength": 1},
        "alias": {"type": "string", "minLength": 5},
        "expiration_time": {"type": "string", "format": "date-time"},
        "organization_id": {"type": "string", "minLength": 24},
        "check_existing": {"type": "boolean"},
        "owner_netid": {"type": "string", "minLength": 1},
    },
}


class PublicCreateTrackingPixel(BaseModel):
    title: str | None = None
    organization_id: str | None = None
    tracking_pixel_extension: str | None = None


CREATE_TRACKING_PIXEL_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "title": {"type": "string", "minLength": 1},
        "tracking_pixel_extension": {"type": "string", "enum": [".png", ".gif"]},
        "organization_id": {"type": "string", "minLength": 24},
    },
}


UPDATE_LINK_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "minProperties": 1,
    "properties": {
        "deleted": {"type": "boolean"},
        "expiration_time": {"type": ["string", "null"]},
    },
}


class PublicLinkPatch(BaseModel):
    deleted: bool | None = None
    expiration_time: str | None = None


class PublicLinkUpdated(BaseModel):
    status: str


class PublicVisitQuery(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    mid: (
        Annotated[str, Field(max_length=512)]
        | Annotated[list[Annotated[str, Field(max_length=512)]], Field(max_length=100)]
        | None
    ) = None
    uid: (
        Annotated[str, Field(max_length=512)]
        | Annotated[list[Annotated[str, Field(max_length=512)]], Field(max_length=100)]
        | None
    ) = None


class PublicVisits(BaseModel):
    visits: list[dict[str, Any]]
