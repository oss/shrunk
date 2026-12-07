from pydantic import BaseModel


class RoleText(BaseModel):
    text: dict[str, str | bool]


class RoleEntity(BaseModel):
    entity: str
    granted_by: str
    comment: str | None = None
    time_granted: str | None = None


class RoleEntities(BaseModel):
    entities: list[RoleEntity]


class RoleValidity(BaseModel):
    valid: bool
    reason: str | None = None


PUT_ROLE_ENTITY_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "comment": {"type": "string"},
    },
}


class RoleGrant(BaseModel):
    comment: str = ""
