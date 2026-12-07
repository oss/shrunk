"""Search request and result wire models."""

from typing import Any
from pydantic import BaseModel, RootModel

MAX_PAGE_SIZE = 100
MAX_SKIP = 2**63 - 1


class LinkSearch(RootModel[dict[str, Any]]):
    pass


class SearchResults(BaseModel):
    count: int
    results: list[dict[str, Any]]


SEARCH_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "set",
        "show_expired_links",
        "show_deleted_links",
        "sort",
        "show_type",
    ],
    "properties": {
        "alias": {"type": "string", "maxLength": 512},
        "url": {"type": "string", "maxLength": 512},
        "title": {"type": "string", "maxLength": 512},
        "query": {"type": "string", "maxLength": 512},
        # Accept an array of sets for multi-filter support
        "set": {
            "type": "array",
            "minItems": 1,
            "maxItems": 100,
            "items": {
                "oneOf": [
                    {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["set"],
                        "properties": {
                            "set": {
                                "type": "string",
                                "enum": ["user", "shared", "all"],
                            },
                        },
                    },
                    {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["set", "org"],
                        "properties": {
                            "set": {
                                "type": "string",
                                "enum": ["org"],
                            },
                            "org": {"type": "string"},
                        },
                    },
                ],
            },
        },
        "show_expired_links": {"type": "boolean"},
        "show_deleted_links": {"type": "boolean"},
        "sort": {
            "type": "object",
            "additionalProperties": False,
            "required": ["key", "order"],
            "properties": {
                "key": {
                    "type": "string",
                    "enum": ["created_time", "title", "visits", "relevance"],
                },
                "order": {
                    "type": "string",
                    "enum": ["ascending", "descending"],
                },
            },
        },
        "pagination": {
            "type": "object",
            "additionalProperties": False,
            "required": ["skip", "limit"],
            "properties": {
                "skip": {"type": "integer", "minimum": 0, "maximum": MAX_SKIP},
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE_SIZE},
            },
        },
        "begin_time": {
            "type": "string",
            "format": "date-time",
        },
        "end_time": {
            "type": "string",
            "format": "date-time",
        },
        "show_type": {
            "type": "string",
            "enum": ["links", "tracking_pixels"],
        },
        "owner": {
            "type": "string",
            "description": "Filter links by owner netid",
            "maxLength": 512,
        },
    },
}


SEARCH_ORG_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["sort", "pagination"],
    "properties": {
        "query": {"type": "string", "maxLength": 512},
        "show_all": {"type": "boolean"},
        "filter_deleted": {"type": "boolean"},
        "filter_role": {
            "type": "array",
            "items": {
                "type": "string",
                "enum": ["admin", "member", "guest", "not_member"],
            },
        },
        "filter_member": {"type": "string"},
        "sort": {
            "type": "object",
            "additionalProperties": False,
            "required": ["key", "order"],
            "properties": {
                "key": {
                    "type": "string",
                    "enum": ["name", "timeCreated", "memberCount", "role", "dateAdded"],
                },
                "order": {
                    "type": "string",
                    "enum": ["ascending", "descending"],
                },
            },
        },
        "pagination": {
            "type": "object",
            "additionalProperties": False,
            "required": ["skip", "limit"],
            "properties": {
                "skip": {"type": "integer", "minimum": 0, "maximum": MAX_SKIP},
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE_SIZE},
            },
        },
    },
}


class OrganizationSearch(RootModel[dict[str, Any]]):
    pass
