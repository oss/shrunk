from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field


class UserInfo(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    netid: str
    privileges: list[str]
    motd: str | None = None


class UserCreate(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")
    netid: str = ""
    roles: str | list[str] = Field(default_factory=list)


class UserDelete(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")
    netid: str = ""


class UserRoleChange(UserDelete):
    role: str = ""
    comment: str | None = None


class UserOperation(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")
    type: str | None = None
    field: str | None = None
    specification: str | None = None
    filterString: str = ""


class UserFilters(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")
    operations: list[UserOperation] = Field(default_factory=list)


class UserList(BaseModel):
    netid: str
    roles: list[str]
    linksCreated: int
    organizations: list[str]


class UserListResponse(BaseModel):
    users: list[UserList]


class UserOptions(BaseModel):
    options: dict[str, list[str] | str | dict[str, str]]


class UserValidity(BaseModel):
    valid: bool


class PositionInfo(BaseModel):
    titles: list[str]
    departments: list[str]
    employmentTypes: list[str]


class UserSummary(UserList):
    date_created: datetime
