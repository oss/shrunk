"""Browser link wire models."""

from typing import Any, Literal, Self
from pydantic import BaseModel, Field, ConfigDict, RootModel, field_validator, model_validator
from bson import ObjectId
from shrunk.models.org import MongoId


class LinkValidity(BaseModel):
    valid: bool
    reason: str | None = None


class LinkVisitCounts(BaseModel):
    total_visits: int
    unique_visits: int


class LinkBrowserStats(BaseModel):
    browsers: list[dict[str, Any]]
    platforms: list[dict[str, Any]]
    referers: list[dict[str, Any]]


class LinkGeoIpStats(BaseModel):
    us: list[dict[str, Any]]
    world: list[dict[str, Any]]


class LinkDailyVisits(BaseModel):
    visits: list[dict[str, Any]]


class LinkDetails(BaseModel):
    id: MongoId = Field(alias="_id")
    title: Any
    long_url: Any
    owner: dict[str, Any]
    created_time: Any
    expiration_time: Any
    domain: Any
    alias: Any
    deleted: Any
    deletion_info: dict[str, Any]
    editors: list[dict[str, Any]]
    viewers: list[dict[str, Any]]
    is_tracking_pixel_link: Any
    may_edit: bool
    may_transfer: bool


ACL_ENTRY_SCHEMA = {
    "type": "object",
    "required": ["_id", "type"],
    "properties": {
        "_id": {"type": "string"},
        "type": {"type": "string", "enum": ["org", "netid"]},
    },
}


MODIFY_ACL_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["entry", "acl", "action"],
    "properties": {
        "entry": ACL_ENTRY_SCHEMA,
        "acl": {"type": "string", "enum": ["editors", "viewers"]},
        "action": {"type": "string", "enum": ["add", "remove"]},
    },
}


class LinkACLChange(BaseModel):
    model_config = ConfigDict(strict=True)
    entry: dict[str, Any]
    acl: Literal["editors", "viewers"]
    action: Literal["add", "remove"]


CREATE_LINK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "title": {"type": "string", "minLength": 1},
        "long_url": {"type": "string", "minLength": 1},
        "alias": {"type": "string", "minLength": 5},
        "expiration_time": {"type": "string", "format": "date-time"},
        "is_tracking_pixel_link": {"type": "boolean"},
        "tracking_pixel_extension": {"type": "string", "enum": [".png", ".gif"]},
        "domain": {
            "type": "string",
            "minLength": 0,
        },  # TODO: Delete this by version 3.2, this is not a properly implemented feature.
        "editors": {
            "type": "array",
            "items": ACL_ENTRY_SCHEMA,
        },
        "viewers": {
            "type": "array",
            "items": ACL_ENTRY_SCHEMA,
        },
        "org_id": {
            "type": "string",
        },
    },
}


def creation_schema(testing: bool) -> dict:
    properties = dict(CREATE_LINK_SCHEMA["properties"])
    if testing:
        properties["bypass_security_measures"] = {"type": "boolean"}
    return {**CREATE_LINK_SCHEMA, "properties": properties}


class LinkCreate(BaseModel):
    model_config = ConfigDict(strict=True)
    title: str | None = None
    long_url: str | None = None
    alias: str | None = None
    expiration_time: str | None = None
    is_tracking_pixel_link: bool = False
    tracking_pixel_extension: Literal[".gif", ".png"] | None = None
    domain: str = ""
    editors: list[dict[str, Any]] = Field(default_factory=list)
    viewers: list[dict[str, Any]] = Field(default_factory=list)
    org_id: str | None = None
    bypass_security_measures: bool = False


class LinkCreated(BaseModel):
    id: MongoId
    alias: str


class LinkOwner(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    type: Literal["netid", "org"]
    id: str = Field(alias="_id", min_length=1, max_length=128)

    @model_validator(mode="after")
    def valid_organization_id(self) -> Self:
        if self.type == "org" and not ObjectId.is_valid(self.id):
            raise ValueError("Organization ID must be a 24-character hexadecimal identifier")
        return self


class LinkPatch(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    title: str | None = Field(default=None, min_length=1)
    long_url: str | None = Field(default=None, json_schema_extra={"format": "uri"})
    expiration_time: str | None = Field(default=None, json_schema_extra={"format": "date-time"})
    alias: str | None = Field(default=None, min_length=5)
    owner: LinkOwner | None = None

    @field_validator("title", "long_url", "alias", "owner")
    @classmethod
    def non_null_field(cls, value: Any) -> Any:
        if value is None:
            raise ValueError("This field cannot be null")
        return value


MODIFY_LINK_SCHEMA = LinkPatch.model_json_schema(by_alias=True)


MODIFY_BULK_ACL_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["link_ids", "entry", "acl", "action"],
    "properties": {
        "link_ids": {
            "type": "array",
            "minItems": 1,
            "uniqueItems": True,
            "items": {
                "type": "string",
            },
        },
        "entry": ACL_ENTRY_SCHEMA,
        "acl": {"type": "string", "enum": ["editors", "viewers"]},
        "action": {"type": "string", "enum": ["add", "remove"]},
    },
}


class LinkBulkACL(LinkACLChange):
    link_ids: list[str]


TRANSFER_BULK_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["link_ids", "owner"],
    "properties": {
        "link_ids": {
            "type": "array",
            "minItems": 1,
            "uniqueItems": True,
            "items": {
                "type": "string",
            },
        },
        "owner": LinkOwner.model_json_schema(by_alias=True),
    },
}


class LinkBulkTransfer(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    link_ids: list[str]
    owner: LinkOwner


BULK_DELETE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["link_ids"],
    "properties": {
        "link_ids": {
            "type": "array",
            "minItems": 1,
            "uniqueItems": True,
            "items": {
                "type": "string",
            },
        }
    },
}


class LinkBulkDelete(BaseModel):
    link_ids: list[str]


BULK_STATS_SECTIONS = (
    "summary",
    "visits",
    "unique-visitors",
    "first-time-visits",
    "locations",
    "browsers",
    "platforms",
    "referrers",
)
BULK_STATS_MAX_LINKS = 1000

BULK_STATS_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["link_ids", "sections"],
    "properties": {
        "link_ids": {
            "type": "array",
            "minItems": 1,
            "maxItems": BULK_STATS_MAX_LINKS,
            "uniqueItems": True,
            "items": {"type": "string", "pattern": "^[0-9a-fA-F]{24}$"},
        },
        "sections": {
            "type": "array",
            "minItems": 1,
            "uniqueItems": True,
            "items": {"type": "string", "enum": list(BULK_STATS_SECTIONS)},
        },
        "start_date": {"type": "string", "maxLength": 64},
        "end_date": {"type": "string", "maxLength": 64},
    },
}


class LinkBulkStats(BaseModel):
    link_ids: list[str]
    sections: list[str]
    start_date: str | None = None
    end_date: str | None = None
