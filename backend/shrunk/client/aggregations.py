from typing import Any, Dict
from collections import OrderedDict


def match_link_id(link_id: str) -> Dict[str, Any]:
    return {"$match": {"link_id": link_id}}


# when added to the end of daily_visits_aggregation it will group by month at the end
chunk_months = {
    "$group": {
        "_id": {
            "month": "$_id.month",
            "year": "$_id.year",
        },
        "days": {
            "$push": {
                "day": "$_id.day",
                "first_time_visits": "$first_time_visits",
                "all_visits": "$all_visits",
            }
        },
    }
}

make_sortable = {
    "$project": {
        "month": "$_id.month",
        "year": "$_id.year",
        "day": "$_id.day",
        "first_time_visits": 1,
        "all_visits": 1,
    }
}

chronological_sort = {
    "$sort": OrderedDict(
        [
            ("year", 1),
            ("month", 1),
            ("day", 1),
        ]
    )
}

clean_results = {
    "$project": {
        "first_time_visits": 1,
        "all_visits": 1,
    }
}


visits_aggregation = [
    {
        "$facet": {
            "totals": [
                {
                    "$group": {
                        "_id": {
                            "year": {"$year": "$time"},
                            "month": {"$month": "$time"},
                            "day": {"$dayOfMonth": "$time"},
                        },
                        "all_visits": {"$sum": 1},
                        "first_time_visits": {"$sum": 0},
                    }
                }
            ],
            "firsts": [
                {"$group": {"_id": "$tracking_id", "first": {"$min": "$time"}}},
                {
                    "$group": {
                        "_id": {
                            "year": {"$year": "$first"},
                            "month": {"$month": "$first"},
                            "day": {"$dayOfMonth": "$first"},
                        },
                        "all_visits": {"$sum": 0},
                        "first_time_visits": {"$sum": 1},
                    }
                },
            ],
        }
    },
    {"$project": {"rows": {"$concatArrays": ["$totals", "$firsts"]}}},
    {"$unwind": "$rows"},
    {"$replaceRoot": {"newRoot": "$rows"}},
    {
        "$group": {
            "_id": "$_id",
            "all_visits": {"$sum": "$all_visits"},
            "first_time_visits": {"$sum": "$first_time_visits"},
        }
    },
    make_sortable,
    chronological_sort,
    clean_results,
]

endpoint_stats_pipeline: list[Dict[str, Any]] = [
    {
        "$match": {
            "$and": [
                {"endpoint": {"$ne": "shrunk.render_index"}},
                {"endpoint": {"$ne": "shrunk.render_login"}},
                {"endpoint": {"$ne": "sso_login"}},
                {"endpoint": {"$ne": "static"}},
                {"endpoint": {"$ne": "redirect_link"}},
                {"endpoint": {"$ne": "error"}},
            ],
        }
    },
    {
        "$group": {
            "_id": "$endpoint",
            "total_visits": {"$sum": "$count"},
            "unique_visits": {"$sum": 1},
        }
    },
    {
        "$project": {
            "_id": 0,
            "endpoint": "$_id",
            "total_visits": 1,
            "unique_visits": 1,
        }
    },
]


admin_users_pipeline: list[Dict[str, Any]] = [
    {"$match": {"role": {"$nin": ["blacklisted", "blocked_url"]}}},
    {"$group": {"_id": "$entity", "total": {"$sum": 1}}},
    {"$count": "count"},
]
