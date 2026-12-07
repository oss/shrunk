"""Keep the generated Mongo search stages aligned with request options."""

from datetime import datetime, timezone

import pytest

from shrunk.client.search import url_search_pipeline


def test_search_pipeline_combines_scope_visibility_sort_and_pagination():
    now = datetime(2026, 10, 1, tzinfo=timezone.utc)
    org_id = "organization-id"
    query = {
        "set": [{"set": "user"}, {"set": "org", "org": org_id}, {"set": "shared"}],
        "title": "Launch",
        "alias": "go",
        "url": "example.com",
        "sort": {"key": "relevance", "order": "ascending"},
        "show_deleted_links": False,
        "show_expired_links": False,
        "begin_time": now,
        "end_time": now,
        "show_type": "links",
        "owner": "owner-id",
        "pagination": {"skip": 4, "limit": 6},
    }

    pipeline = url_search_pipeline("alice", query, [org_id])
    matches = [stage["$match"] for stage in pipeline if "$match" in stage]
    assert matches[0] == {"alias": {"$not": {"$regex": "^who-"}}}
    assert matches[1]["$and"] == [
        {"title": {"$regex": "Launch", "$options": "i"}},
        {"alias": {"$regex": "go", "$options": "i"}},
        {"long_url": {"$regex": r"example\.com", "$options": "i"}},
    ]
    assert matches[2]["$or"][0] == {"owner._id": "alice"}
    assert matches[-2] == {
        "$or": [
            {"is_tracking_pixel_link": {"$eq": False}},
            {"is_tracking_pixel_link": {"$exists": False}},
        ]
    }
    assert matches[-1] == {"owner._id": "owner-id"}
    score_stage = next(stage for stage in pipeline if stage.get("$addFields", {}).get("text_search_score"))
    assert score_stage["$addFields"]["text_search_score"]["$cond"]["then"] == 100
    sorts = [stage for stage in pipeline if "$sort" in stage]
    assert sorts == [{"$sort": {"text_search_score": 1, "_id": 1}}]
    assert not any("$group" in stage or "$replaceRoot" in stage for stage in pipeline)
    assert pipeline[-1]["$facet"]["result"] == [{"$skip": 4}, {"$limit": 6}]


def test_search_pipeline_all_scope_and_sort_validation():
    query = {"set": [{"set": "all"}], "sort": {"key": "title", "order": "ascending"}, "show_type": "all"}
    pipeline = url_search_pipeline("alice", query, [])
    assert not any(stage.get("$match", {}).get("$or") == [] for stage in pipeline)
    assert [stage for stage in pipeline if "$sort" in stage] == [{"$sort": {"title": -1, "_id": -1}}]
    assert pipeline[-1]["$facet"]["result"] == [{"$skip": 0}, {"$limit": 100}]

    query["sort"]["key"] = "unexpected"
    with pytest.raises(RuntimeError, match="Bad sort key unexpected"):
        url_search_pipeline("alice", query, [])
