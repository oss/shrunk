"""Module for the user system client"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Union, cast


from .exceptions import InvalidEntity


def user_summary_pipeline(netid: str) -> List[Dict[str, Any]]:
    """Build a user-summary aggregation query."""
    return [
        {
            "$match": {
                "netid": netid,
            }
        },
        {
            "$project": {
                "netid": 1,
                "roles": {
                    "$map": {  # only get the role name
                        "input": "$roles",
                        "as": "role",
                        "in": "$$role.role",
                    }
                },
                "date_created": 1,
            }
        },
        {
            "$lookup": {
                "from": "urls",
                "let": {"user_netid": "$netid"},
                "pipeline": [
                    {"$match": {"$expr": {"$eq": ["$owner._id", "$$user_netid"]}}},
                    {"$count": "count"},
                ],
                "as": "link_count",
            }
        },
        {"$addFields": {"linksCreated": {"$ifNull": [{"$first": "$link_count.count"}, 0]}}},
        {"$project": {"link_count": 0}},
        {
            "$lookup": {
                "from": "organizations",
                "let": {"user_netid": "$netid"},
                "pipeline": [
                    {"$unwind": "$members"},
                    {"$match": {"$expr": {"$eq": ["$members.netid", "$$user_netid"]}}},
                    {"$project": {"name": 1, "_id": 0}},
                ],
                "as": "organizations",
            }
        },
        {
            "$addFields": {
                "organizations": {
                    "$map": {
                        "input": "$organizations",
                        "as": "org",
                        "in": "$$org.name",
                    }
                }
            }
        },
    ]


USER_ROLES = ("admin", "power_user", "facstaff", "whitelisted", "blacklisted", "guest")


def user_document(netid: str, role: Union[str, List[str]], grantor: Optional[str] = "system") -> Dict[str, Any]:
    names = [role] if isinstance(role, str) else role
    if not isinstance(names, list) or any(not isinstance(name, str) or name not in USER_ROLES for name in names):
        raise InvalidEntity("Invalid user roles")
    now = datetime.now(timezone.utc)
    return {
        "netid": netid,
        "roles": [
            {"role": name, "granted_by": grantor, "comment": "", "time_granted": now} for name in dict.fromkeys(names)
        ],
        "date_created": now,
    }


def user_list_pipeline(operations: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    pipeline: List[Dict[str, Any]] = [
        {
            "$match": {
                "netid": {"$exists": True},
            }
        },
        {
            "$project": {
                "netid": 1,
                "roles": {
                    "$map": {  # only get the role name
                        "input": "$roles",
                        "as": "role",
                        "in": "$$role.role",
                    }
                },
            }
        },
        {
            "$lookup": {
                "from": "urls",
                "let": {"user_netid": "$netid"},
                "pipeline": [
                    {"$match": {"$expr": {"$eq": ["$owner._id", "$$user_netid"]}}},
                    {"$count": "count"},
                ],
                "as": "link_count",
            }
        },
        {"$addFields": {"linksCreated": {"$ifNull": [{"$first": "$link_count.count"}, 0]}}},
        {"$project": {"link_count": 0}},
        {
            "$lookup": {
                "from": "organizations",
                "let": {"user_netid": "$netid"},
                "pipeline": [
                    {
                        "$match": {
                            "$expr": {
                                "$or": [
                                    {
                                        "$in": [
                                            "$$user_netid",
                                            {"$ifNull": ["$members.netid", []]},
                                        ]
                                    },
                                    {
                                        "$in": [
                                            "$$user_netid",
                                            {"$ifNull": ["$guests.netid", []]},
                                        ]
                                    },
                                ]
                            }
                        }
                    },
                    {"$project": {"name": 1, "_id": 0}},
                ],
                "as": "organizations",
            }
        },
        {
            "$addFields": {
                "organizations": {
                    "$map": {
                        "input": "$organizations",
                        "as": "org",
                        "in": "$$org.name",
                    }
                }
            }
        },
    ]

    # Apply operations to filter and sort users
    ops_pipeline: List[Dict[str, Any]] = []
    for operation in operations:
        op_type = operation.get("type")
        op_field = operation.get("field")
        op_spec = operation.get("specification")
        op_fs = cast(str, operation.get("filterString", ""))

        if op_type == "filter":
            if op_field == "netid" and op_spec == "matches":
                ops_pipeline.append({"$match": {op_field: op_fs}})
            elif op_field in ["organizations", "roles"] and op_spec == "contains":
                filter_values = [val.strip() for val in op_fs.split(",")]
                ops_pipeline.append({"$match": {op_field: {"$in": filter_values}}})
            elif op_field == "linksCreated":
                if op_spec == "lt":
                    ops_pipeline.append({"$match": {"linksCreated": {"$lt": int(op_fs)}}})
                elif op_spec == "gt":
                    ops_pipeline.append({"$match": {"linksCreated": {"$gt": int(op_fs)}}})
                else:
                    pass  # should never reach here
        elif op_type == "sort":
            sort_order = 1 if op_spec == "asc" else -1
            ops_pipeline.append({"$sort": {op_field: sort_order}})

    pipeline.extend(ops_pipeline)

    return pipeline


def format_position_info(position_info: Dict[str, List[str]]) -> Dict[str, List[str]]:
    if not position_info:
        return {
            "titles": ["LDAP queries disabled"],
            "departments": ["LDAP queries disabled"],
            "employmentTypes": ["LDAP queries disabled"],
        }

    formatted_position_info = {
        "titles": position_info.get("title", ["No titles found"]),
        "departments": position_info.get("rutgersEduStaffDepartment", ["No departments found"]),
        "employmentTypes": position_info.get("employeeType", ["No employment types found"]),
    }
    return formatted_position_info


def get_user_system_options() -> Dict[str, Any]:
    """Get options related to the user system"""
    return {
        "TYPE_OPTIONS": ["filter", "sort"],
        "FIELD_STRING_OPTIONS": ["netid"],
        "FIELD_ARRAY_STRING_OPTIONS": ["organizations", "roles"],
        "FIELD_NUMBER_OPTIONS": ["linksCreated"],
        "FIELD_OPTIONS": [
            "netid",
            "organizations",
            "roles",
            "linksCreated",
        ],
        "SPECIFICATION_FILTER_STRING_OPTIONS": ["matches"],
        "SPECIFICATION_FILTER_ARRAY_STRING_OPTIONS": ["contains"],
        "SPECIFICATION_FILTER_NUMBER_OPTIONS": ["lt", "gt"],
        "SPECIFICATION_SORT_OPTIONS": ["asc", "desc"],
        "INTERNAL_TO_EXTERNAL": {
            "filter": "Filter",
            "sort": "Sort",
            "netid": "NetID",
            "organizations": "Organizations",
            "roles": "Roles",
            "linksCreated": "Links Created",
            "matches": "Matches",
            "contains": "Contains",
            "lt": "Less Than",
            "gt": "Greater Than",
            "desc": "Descending",
            "asc": "Ascending",
        },
        "FILTER_STRING_PLACEHOLDER": "Input filter string",
        "FILTER_NUMBER_PLACEHOLDER": "Input filter number",
    }
