"""Browser organization schemas and typed wire models shared during migration."""

from datetime import datetime
from typing import Annotated, Literal, Any
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, RootModel
from shrunk.models.search import MAX_SKIP

MongoId = Annotated[str, BeforeValidator(str)]


class ListOrganizations(BaseModel):
    which: Literal["user", "all"]


class OrgMember(BaseModel):
    model_config = ConfigDict(extra="allow")
    netid: str
    role: str
    timeCreated: datetime | None = None


class OrgContents(BaseModel):
    model_config = ConfigDict(extra="allow")
    name: str
    members: list[OrgMember]
    timeCreated: datetime | None = None
    role: str | None = None


class OrgSummary(OrgContents):
    id: MongoId


class OrganizationList(BaseModel):
    orgs: list[OrgSummary]


LIST_ORGS_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["which"],
    "properties": {
        "which": {
            "type": "string",
            "enum": ["user", "all"],
        },
    },
}

CREATE_ORG_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["name"],
    "properties": {
        "name": {
            "type": "string",
            "pattern": r"^[a-zA-Z0-9_.,\- ]*$",
            "minLength": 1,
        },
    },
}

VALIDATE_NAME_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["name"],
    "properties": {
        "name": {"type": "string"},
    },
}

VALIDATE_NETID_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["netid"],
    "properties": {
        "netid": {"type": "string"},
    },
}

MODIFY_ORG_MEMBER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "role": {"type": "string", "enum": ["admin", "member", "guest"]},
    },
}

ACCESS_TOKEN_ORG_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title", "description", "permissions"],
    "properties": {
        "organizationId": {"type": "string"},
        "title": {"type": "string"},
        "description": {"type": "string"},
        "permissions": {"type": "array"},
    },
}


class CreateOrganization(BaseModel):
    name: str


class OrganizationCreated(BaseModel):
    id: MongoId
    name: str


class AssociatedUrls(BaseModel):
    hasAssociatedUrls: bool


class OrganizationValidity(BaseModel):
    valid: bool
    reason: str | None = None


class OrganizationPermissions(BaseModel):
    permissions: list[str]


class MemberChange(BaseModel):
    role: Literal["admin", "member", "guest"] | None = None


class StoredOrganization(OrgContents):
    id: MongoId = Field(alias="_id")


class OrganizationLinks(RootModel[list[dict[str, Any]]]):
    pass


def default_organization_link_roles() -> list[Literal["owner", "editor", "viewer"]]:
    return ["owner", "editor", "viewer"]


class OrganizationLinkSearch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    title: str = Field(default="", max_length=2048)
    alias: str = Field(default="", max_length=2048)
    owner: str = Field(default="", max_length=2048)
    url: str = Field(default="", max_length=2048)
    roles: list[Literal["owner", "editor", "viewer"]] = Field(
        default_factory=default_organization_link_roles, max_length=3
    )
    show_expired: bool = False
    show_deleted: bool = False
    show_type: Literal["links", "tracking_pixels"] = "links"
    sort_key: Literal["relevance", "created_time", "title", "visits"] = "relevance"
    sort_order: Literal["ascending", "descending"] = "descending"
    begin_time: datetime | None = Field(default=None, strict=False)
    end_time: datetime | None = Field(default=None, strict=False)
    skip: int = Field(default=0, ge=0, le=MAX_SKIP)
    limit: int = Field(default=10, ge=1, le=100)


class OrganizationLinkSearchResults(BaseModel):
    count: int
    results: list[dict[str, Any]]


class OrganizationStats(BaseModel):
    total_links: int
    total_visits: int
    unique_visits: int


class OrganizationVisitRow(BaseModel):
    model_config = ConfigDict(extra="allow")
    netid: str
    total_visits: int
    unique_visits: int


class OrganizationVisits(BaseModel):
    visits: list[OrganizationVisitRow]


class GeoIpBucket(BaseModel):
    code: str
    value: int


class GeoIpGroups(BaseModel):
    us: list[GeoIpBucket]
    world: list[GeoIpBucket]


class OrganizationGeoIp(BaseModel):
    geoip: GeoIpGroups


class DomainDetails(BaseModel):
    # Preserve existing admin-only request/error semantics for historical inputs.
    org_name: Any = None
    domain_name: Any = None


class TokenSummary(BaseModel):
    id: str
    title: str
    owner: str
    description: str
    created_by: str
    created_date: datetime
    permissions: list[str]
    deleted: bool
    deleted_by: str | None
    deleted_time: datetime | None


class OrganizationTokens(BaseModel):
    tokens: list[TokenSummary]


class TokenCreate(BaseModel):
    organizationId: str | None = None
    title: str
    description: str
    permissions: list[Any]


class TokenCreated(BaseModel):
    access_token: str
