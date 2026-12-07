"""Administrative analytics wire models."""

from typing import Any
from pydantic import BaseModel


class EndpointStatistics(BaseModel):
    stats: list[dict[str, Any]]


OVERVIEW_STATS_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "range": {
            "type": "object",
            "additionalProperties": False,
            "required": ["begin", "end"],
            "properties": {
                "begin": {"type": "string", "format": "date-time"},
                "end": {"type": "string", "format": "date-time"},
            },
        },
    },
}


class OverviewRequest(BaseModel):
    range: dict[str, str] | None = None


class OverviewStatistics(BaseModel):
    links: int
    visits: int
    users: int
