"""Public v1 organization wire models, separate from browser summaries."""

from pydantic import BaseModel, Field
from shrunk.models.org import MongoId


class PublicOrganization(BaseModel):
    orgId: MongoId
    name: str
    members: list[str]


class PublicOrganizations(BaseModel):
    organizations: list[PublicOrganization]


class PublicUserOrganization(BaseModel):
    orgId: MongoId
    name: str
    role: str


class PublicUserOrganizations(BaseModel):
    organizations: list[PublicUserOrganization]


class PublicCreateOrganization(BaseModel):
    name: str
    owner_netid: str


class PublicOrganizationCreatedData(BaseModel):
    id: MongoId = Field(alias="_id")
    name: str


class PublicOrganizationCreated(BaseModel):
    organization: PublicOrganizationCreatedData


CREATE_ORGANIZATION_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["name", "owner_netid"],
    "properties": {
        "name": {"type": "string", "minLength": 1},
        "owner_netid": {"type": "string", "minLength": 1},
    },
}
