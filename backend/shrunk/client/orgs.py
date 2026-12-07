"""Organization policy helpers and aggregation pipelines."""

from typing import Any, Dict, Optional, List
import re

from bson import ObjectId


from .exceptions import (
    LastOrganizationAdmin,
)


def check_last_admin(org: Dict[str, Any], netid: str, role: Optional[str]) -> None:
    members = org.get("members", [])
    if role != "admin" and any(member["netid"] == netid and member["role"] == "admin" for member in members):
        if sum(member["role"] == "admin" for member in members) <= 1:
            raise LastOrganizationAdmin


def member_link_lookup(field: str) -> Dict[str, Any]:
    return {
        "$lookup": {
            "from": "urls",
            "let": {"member": field},
            "pipeline": [
                {
                    "$match": {
                        "$expr": {
                            "$or": [
                                {"$and": [{"$eq": ["$owner.type", "netid"]}, {"$eq": ["$owner._id", "$$member"]}]},
                                {"$and": [{"$eq": [{"$type": "$owner"}, "missing"]}, {"$eq": ["$netid", "$$member"]}]},
                            ]
                        }
                    }
                },
            ],
            "as": "links",
        }
    }


def org_summary_pipeline(netid: str, only_member_orgs: bool) -> List[Dict[str, Any]]:
    aggregation: List[Dict[str, Any]] = [{"$match": {"name": {"$not": {"$regex": "^who-"}}}}]
    if only_member_orgs:
        aggregation.append(
            {
                "$match": {"$and": [{"members.netid": netid}, {"deleted": False}]},
            }
        )
    aggregation += [
        {
            "$addFields": {
                "member": {
                    "$arrayElemAt": [
                        {
                            "$filter": {
                                "input": "$members",
                                "as": "member",
                                "cond": {"$eq": ["$$member.netid", netid]},
                            }
                        },
                        0,
                    ]
                }
            },
        },
        {
            "$addFields": {
                "id": "$_id",
                "role": {
                    "$cond": {
                        "if": {"$ne": ["$member", None]},
                        "then": "$member.role",
                        "else": None,
                    }
                },
            },
        },
        {
            "$project": {
                "_id": 0,
                "member": 0,
            },
        },
    ]
    return aggregation


def org_links_pipeline(org_id: ObjectId) -> List[Dict[str, Any]]:
    pipeline: List[Dict[str, Any]] = [
        {
            "$match": {
                "deleted": False,
                "alias": {"$not": {"$regex": "^who-"}},
                "$or": [
                    {
                        "$and": [{"owner.type": "org"}, {"owner._id": org_id}],
                    },
                    {"viewers._id": org_id},
                ],
            }
        },
        {
            "$lookup": {
                "from": "organizations",
                "localField": "owner._id",
                "foreignField": "_id",
                "as": "owner_org",
            }
        },
        {
            "$addFields": {
                "canEdit": {
                    "$cond": {
                        "if": {
                            "$or": [
                                {"$eq": ["$owner._id", org_id]},
                                {"$in": [org_id, "$editors._id"]},
                            ]
                        },
                        "then": True,
                        "else": False,
                    }
                },
                "role": {
                    "$cond": {
                        "if": {"$eq": ["$owner._id", org_id]},
                        "then": "owner",
                        "else": {
                            "$cond": {
                                "if": {"$in": [org_id, "$editors._id"]},
                                "then": "editor",
                                "else": "viewer",
                            }
                        },
                    }
                },
                "owner.org_name": {
                    "$cond": [
                        {"$eq": ["$owner.type", "org"]},
                        {"$first": "$owner_org.name"},
                        "$owner._id",
                    ]
                },
            }
        },
        {"$project": {"owner_org": 0}},
    ]
    return pipeline


def org_stats_pipeline(org_id: ObjectId) -> List[Dict[str, Any]]:
    pipeline: List[Dict[str, Any]] = [
        {
            "$match": {
                "$or": [
                    {
                        "$and": [{"owner.type": "org"}, {"owner._id": org_id}],
                    },
                    {"viewers._id": org_id},
                ]
            }
        },
        {
            "$group": {
                "_id": None,
                "total_links": {"$sum": 1},
                "total_visits": {"$sum": "$visits"},
                "unique_visits": {"$sum": "$unique_visits"},
            }
        },
        {
            "$project": {
                "_id": 0,
            }
        },
    ]
    return pipeline


def org_visit_pipeline(org_id: ObjectId) -> List[Dict[str, Any]]:
    pipeline: List[Dict[str, Any]] = [
        {"$match": {"_id": org_id}},
        {"$unwind": {"path": "$members"}},
        {"$replaceRoot": {"newRoot": "$members"}},
        {"$project": {"netid": 1}},
        member_link_lookup("$netid"),
        {
            "$addFields": {
                "total_visits": {"$sum": "$links.visits"},
                "unique_visits": {"$sum": "$links.unique_visits"},
            }
        },
        {"$project": {"links": 0}},
    ]
    return pipeline


def org_geoip_pipeline(org_id: ObjectId) -> List[Dict[str, Any]]:
    def not_null(field: str) -> List[Dict[str, Any]]:
        return [{"$match": {field: {"$exists": True, "$ne": None}}}]

    def group_by(op: str) -> List[Dict[str, Any]]:
        return [{"$group": {"_id": op, "value": {"$sum": 1}}}, {"$sort": {"_id": 1}}]

    filter_us: List[Dict[str, Any]] = [{"$match": {"country_code": "US"}}]

    rename_id: List[Dict[str, Any]] = [
        {"$addFields": {"code": "$_id"}},
        {"$project": {"_id": 0}},
    ]

    aggregation: List[Dict[str, Any]] = [
        {"$match": {"_id": org_id}},
        {"$unwind": "$members"},
        member_link_lookup("$members.netid"),
        {"$unwind": "$links"},
        {"$replaceRoot": {"newRoot": "$links"}},
        {
            "$lookup": {
                "from": "visits",
                "localField": "_id",
                "foreignField": "link_id",
                "as": "visits",
            }
        },
        {"$unwind": "$visits"},
        {"$replaceRoot": {"newRoot": "$visits"}},
        {
            "$facet": {
                "us": filter_us + not_null("state_code") + group_by("$state_code") + rename_id,
                "world": not_null("country_code") + group_by("$country_code") + rename_id,
            }
        },
    ]
    return aggregation


def org_search_pipeline(netid: str, query: Dict[str, Any]) -> List[Dict[str, Any]]:
    pipeline: List[Dict[str, Any]] = [{"$match": {"name": {"$not": {"$regex": "^who-"}}}}]

    # Match by name
    if "query" in query and query["query"]:
        # Escape regex characters to prevent ReDoS or query injection
        escaped_query = re.escape(query["query"])
        pipeline.append({"$match": {"name": {"$regex": escaped_query, "$options": "i"}}})

    # Fields for Metrics and Relationship
    pipeline.append(
        {
            "$addFields": {
                "memberCount": {"$size": "$members"},
                "my_member_info": {
                    "$first": {
                        "$filter": {
                            "input": "$members",
                            "as": "m",
                            "cond": {"$eq": ["$$m.netid", netid]},
                        }
                    }
                },
            }
        }
    )

    pipeline.append(
        {
            "$addFields": {
                "role": {"$ifNull": ["$my_member_info.role", None]},
                "dateAdded": {"$ifNull": ["$my_member_info.timeCreated", None]},
            }
        }
    )

    # Filter Access
    if not query.get("filter_deleted", False):
        pipeline.append({"$match": {"deleted": False}})

    if not query.get("show_all", False):
        pipeline.append({"$match": {"role": {"$ne": None}}})

    # Filter by Role
    if "filter_role" in query and len(query["filter_role"]) > 0:
        selected_roles = [role for role in query["filter_role"] if role != "not_member"]
        role_clauses: List[Dict[str, Any]] = []

        if len(selected_roles) > 0:
            role_clauses.append({"role": {"$in": selected_roles}})

        if "not_member" in query["filter_role"]:
            role_clauses.append({"role": None})

        if len(role_clauses) == 1:
            pipeline.append({"$match": role_clauses[0]})
        elif len(role_clauses) > 1:
            pipeline.append({"$match": {"$or": role_clauses}})

    # Filter by Member NetID
    if "filter_member" in query and query["filter_member"]:
        pipeline.append({"$match": {"members.netid": query["filter_member"]}})

    # Sort
    sort_key = query["sort"]["key"]
    sort_order = 1 if query["sort"]["order"] == "ascending" else -1

    # Map frontend keys to backend fields
    key_map = {
        "name": "name",
        "timeCreated": "timeCreated",
        "memberCount": "memberCount",
        "role": "role",
        "dateAdded": "dateAdded",
    }

    mongo_key = key_map.get(sort_key, "name")
    pipeline.append({"$sort": {mongo_key: sort_order, "_id": 1}})

    # Pagination
    pipeline.append(
        {
            "$facet": {
                "count": [{"$count": "count"}],
                "results": [
                    {"$skip": query["pagination"]["skip"]},
                    {"$limit": query["pagination"]["limit"]},
                ],
            }
        }
    )

    return pipeline


def prepare_org_search_result(result: Dict[str, Any] | None) -> Dict[str, Any]:
    if result is None:
        return {"count": 0, "results": []}
    count = result["count"][0]["count"] if result["count"] else 0
    for row in result["results"]:
        row["id"] = row.pop("_id")
        row.pop("my_member_info", None)
    return {"count": count, "results": result["results"]}
