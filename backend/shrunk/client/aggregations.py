from datetime import datetime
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

# Daily statistics are reported in Rutgers' calendar: Eastern time, with daylight saving.
REPORTING_TIMEZONE = "America/New_York"

COUNTS = ("all_visits", "first_time_visits", "unique_visits")


def _day(field: str) -> Dict[str, Any]:
    return {
        part: {f"${operator}": {"date": field, "timezone": REPORTING_TIMEZONE}}
        for part, operator in (("year", "year"), ("month", "month"), ("day", "dayOfMonth"))
    }


def _counts(**values: Any) -> Dict[str, Any]:
    return {name: {"$sum": values.get(name, 0)} for name in COUNTS}


make_sortable = {
    "$project": {
        "month": "$_id.month",
        "year": "$_id.year",
        "day": "$_id.day",
        **{name: 1 for name in COUNTS},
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

clean_results = {"$project": {name: 1 for name in COUNTS}}


def visits_aggregation(start: datetime, end: datetime) -> list[Dict[str, Any]]:
    """Per Eastern day in [start, end]: all visits; unique visits (distinct visitors that day); first-time visits
    (visitors whose first-ever visit to the link was that day). Expects every visit of the link, not just the range,
    since a visitor's first visit can come before it."""
    in_range = {"$gte": start, "$lte": end}
    return [
        {
            "$facet": {
                "totals": [
                    {"$match": {"time": in_range}},
                    {"$group": {"_id": _day("$time"), **_counts(all_visits=1)}},
                ],
                "firsts": [
                    {"$group": {"_id": "$tracking_id", "first": {"$min": "$time"}}},
                    {"$match": {"first": in_range}},
                    {"$group": {"_id": _day("$first"), **_counts(first_time_visits=1)}},
                ],
                "uniques": [
                    {"$match": {"time": in_range}},
                    {"$group": {"_id": {"day": _day("$time"), "visitor": "$tracking_id"}}},
                    {"$group": {"_id": "$_id.day", **_counts(unique_visits=1)}},
                ],
            }
        },
        {"$project": {"rows": {"$concatArrays": ["$totals", "$firsts", "$uniques"]}}},
        {"$unwind": "$rows"},
        {"$replaceRoot": {"newRoot": "$rows"}},
        {"$group": {"_id": "$_id", **{name: {"$sum": f"${name}"} for name in COUNTS}}},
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
