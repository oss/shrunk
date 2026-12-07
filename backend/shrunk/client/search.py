"""Permission-scoped search pipelines and result formatting."""

from typing import Any, Dict, List
from datetime import datetime, timezone
import re
from werkzeug.exceptions import BadRequest
from shrunk.models.search import MAX_PAGE_SIZE

MAX_SEARCH_FIELD = 512


def validate_search_fields(query: Dict[str, Any], fields: tuple[str, ...]) -> None:
    """Reject non-string or oversized free-text fields before they reach a database operator."""
    for field in fields:
        if field in query and (not isinstance(query[field], str) or len(query[field]) > MAX_SEARCH_FIELD):
            raise BadRequest("Search fields must be strings of at most 512 characters.")


def shared_link_filter(user_netid: str, member_org_ids: List[Any]) -> Dict[str, Any]:
    clauses: List[Dict[str, Any]] = [{"viewers._id": user_netid}]
    if member_org_ids:
        clauses.append({"viewers._id": {"$in": member_org_ids}})
    return {"$or": clauses}


def _text_search_stages(query: Dict[str, Any]) -> List[Dict[str, Any]]:
    search_filters = []
    exact_score_conditions = []

    if query.get("title"):
        search_filters.append({"title": {"$regex": re.escape(query["title"]), "$options": "i"}})
        exact_score_conditions.append({"$eq": ["$title", {"$literal": query["title"]}]})

    if query.get("alias"):
        search_filters.append({"alias": {"$regex": re.escape(query["alias"]), "$options": "i"}})
        exact_score_conditions.append({"$eq": ["$alias", {"$literal": query["alias"]}]})

    if query.get("url"):
        search_filters.append({"long_url": {"$regex": re.escape(query["url"]), "$options": "i"}})
        exact_score_conditions.append({"$eq": ["$long_url", {"$literal": query["url"]}]})

    if not search_filters:
        return []
    return [
        {"$match": {"$and": search_filters}},
        # Add optional relevance scoring.
        {
            "$addFields": {
                "text_search_score": {
                    "$cond": {
                        "if": {"$or": exact_score_conditions},
                        "then": 100,
                        "else": 0,
                    }
                }
            }
        },
    ]


def _search_scope_stage(user_netid: str, query: Dict[str, Any], member_org_ids: List[Any]) -> Dict[str, Any] | None:
    sets = [item["set"] for item in query["set"]]
    set_filters: List[Dict[str, Any]] = [{"owner._id": user_netid}] if "user" in sets else []

    org_ids = [item["org"] for item in query["set"] if item["set"] == "org"]
    if org_ids:
        set_filters.append(
            {
                "$or": [
                    {"viewers": {"$elemMatch": {"_id": {"$in": org_ids}}}},
                    {"$and": [{"owner.type": "org"}, {"owner._id": {"$in": org_ids}}]},
                ]
            }
        )
    if "shared" in sets:
        set_filters.append(shared_link_filter(user_netid, member_org_ids))
    return {"$match": {"$or": set_filters}} if "all" not in sets else None


def _search_sort(query: Dict[str, Any]) -> Dict[str, int]:
    sort_key = {
        "created_time": "timeCreated",
        "visits": "visits",
        "title": "title",
    }.get(query["sort"]["key"])
    sort_order = 1 if query["sort"]["order"] == "ascending" else -1
    if query["sort"]["key"] == "title":
        sort_order *= -1
    elif query["sort"]["key"] == "relevance":
        sort_key = (
            "text_search_score" if any(query.get(field) for field in ("title", "alias", "url")) else "timeCreated"
        )
    if sort_key is None and query["sort"]["key"] != "relevance":
        raise RuntimeError(f"Bad sort key {query['sort']['key']}")
    assert sort_key is not None
    return {sort_key: sort_order, "_id": sort_order}


def _visibility_stages(query: Dict[str, Any]) -> List[Dict[str, Any]]:
    stages: List[Dict[str, Any]] = []
    if not query.get("show_deleted_links", False):
        stages.append({"$match": {"deleted": {"$ne": True}}})
    if not query.get("show_expired_links", False):
        stages.append({"$match": {"is_expired": False}})
    if "begin_time" in query:
        stages.append({"$match": {"timeCreated": {"$gte": query["begin_time"]}}})
    if "end_time" in query:
        stages.append({"$match": {"timeCreated": {"$lte": query["end_time"]}}})
    if query["show_type"] == "tracking_pixels":
        stages.append({"$match": {"is_tracking_pixel_link": {"$exists": True, "$eq": True}}})
    if query["show_type"] == "links":
        stages.append(
            {
                "$match": {
                    "$or": [{"is_tracking_pixel_link": {"$eq": False}}, {"is_tracking_pixel_link": {"$exists": False}}]
                }
            }
        )
    if "owner" in query and query["owner"]:
        stages.append({"$match": {"owner._id": query["owner"]}})
    return stages


def url_search_pipeline(user_netid: str, query: Dict[str, Any], member_org_ids: List[Any]) -> List[Dict[str, Any]]:
    # Build each independent part from the request, keeping the execution order explicit.
    pipeline: List[Dict[str, Any]] = [
        {"$match": {"alias": {"$not": {"$regex": "^who-"}}}},
        *_text_search_stages(query),
    ]
    scope_stage = _search_scope_stage(user_netid, query, member_org_ids)
    if scope_stage is not None:
        pipeline.append(scope_stage)

    now = datetime.now(timezone.utc)
    pipeline.append(
        {
            "$addFields": {
                "is_expired": {
                    "$and": [
                        {"$toBool": "$expiration_time"},
                        {"$gte": [now, "$expiration_time"]},
                    ],
                },
            },
        }
    )
    pipeline.extend(_visibility_stages(query))
    pipeline.append({"$sort": _search_sort(query)})

    facet = {"count": [{"$count": "count"}], "result": [{"$skip": 0}, {"$limit": MAX_PAGE_SIZE}]}
    if "pagination" in query:
        facet["result"] = [
            {"$skip": query["pagination"]["skip"]},
            {"$limit": query["pagination"]["limit"]},
        ]
    pipeline.append({"$facet": facet})
    return pipeline


def prepare_search_result(res: Dict[str, Any], may_edit: bool, may_delete: bool, may_transfer: bool) -> Dict[str, Any]:
    expiration_time = res.get("expiration_time") or None
    prepared = {
        "_id": res["_id"],
        "title": res["title"],
        "long_url": res["long_url"],
        "created_time": res["timeCreated"],
        "expiration_time": expiration_time,
        "visits": res["visits"],
        "domain": res.get("domain", None),
        "unique_visits": res.get("unique_visits", 0),
        "owner": res["owner"],
        "alias": res["alias"],
        "is_expired": res["is_expired"],
        "may_edit": may_edit,
        "may_delete": may_delete,
        "may_transfer": may_transfer,
        "is_tracking_pixel_link": (res["is_tracking_pixel_link"] if "is_tracking_pixel_link" in res else False),
        "editors": res["editors"],
        "viewers": res["viewers"],
    }

    if res.get("deleted"):
        prepared["deletion_info"] = {
            "deleted_by": res["deleted_by"],
            "deleted_time": res["deleted_time"],
        }

    return prepared
