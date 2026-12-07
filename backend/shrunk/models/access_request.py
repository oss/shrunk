"""Access-request wire fields."""

from pydantic import BaseModel


class PendingAccessRequest(BaseModel):
    link_id: str
    title: str | None
    request_token: str
    requesting_netid: str
    request_time: str


class PendingAccessRequests(BaseModel):
    requests: list[PendingAccessRequest]
