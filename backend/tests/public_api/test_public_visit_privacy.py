"""Public visit reads expose the anonymized projection only, scoped to the token's organization."""

from datetime import datetime, timezone

import pytest
from bson import ObjectId

from shrunk.client.access_tokens_async import create_token
from tests.helpers import run_database_operation, seed_link, seed_organization


@pytest.fixture
def tenants(db):
    first, second = seed_organization(db, "First"), seed_organization(db, "Second")
    link, alias = seed_link(db, "t", "https://example.com", None, None, {"type": "org", "_id": first}, "127.0.0.1")
    db.db.visits.insert_one(
        {
            "link_id": link,
            "alias": alias,
            "source_ip": "203.0.113.9",
            "user_agent": "Example browser",
            "referer": "https://example.org/path?token=secret",
            "time": datetime.now(timezone.utc),
            "mid": "campaign",
            "uid": "reader",
            "country_code": "US",
            "state_code": "NJ",
            "extra_private": "not public",
        }
    )
    return first, second, link


def headers(db, org):
    token = run_database_operation(db, create_token, {"type": "org", "_id": org}, "t", "d", "alice", ["read:links"])
    return {"Authorization": f"Bearer {token}"}


def test_visits_hide_source_ip_and_unlisted_fields(client, db, tenants):
    first, _, link = tenants
    reply = client.post(f"/api/v1/links/{first}/{link}/visits", headers=headers(db, first), json={})
    assert reply.status_code == 200
    visit = reply.json()["visits"][0]
    assert "source_ip" not in visit
    assert "extra_private" not in visit
    assert visit["visitor_id"]
    assert visit["referer"] == "example.org"
    assert (visit["user_agent"], visit["mid"], visit["uid"]) == ("Example browser", "campaign", "reader")


def test_other_organization_cannot_read_visits(client, db, tenants):
    first, second, link = tenants
    assert client.post(f"/api/v1/links/{second}/{link}/visits", headers=headers(db, second), json={}).status_code == 403
    assert client.post(f"/api/v1/links/{first}/{link}/visits", headers=headers(db, second), json={}).status_code == 403


@pytest.mark.parametrize(
    "body", [{"mid": {"$ne": None}}, {"uid": {"$regex": "x"}}, {"mid": ["ok", {}]}, {"uid": 1}, [], "x", {"extra": "x"}]
)
def test_operator_filters_are_rejected(client, db, tenants, body):
    first, _, link = tenants
    assert client.post(f"/api/v1/links/{first}/{link}/visits", headers=headers(db, first), json=body).status_code == 400


@pytest.mark.parametrize(
    ("body", "count"),
    [
        ({}, 1),
        ({"mid": None, "uid": None}, 1),
        ({"mid": "campaign", "uid": ["reader"]}, 1),
        ({"mid": []}, 0),
        ({"uid": "other"}, 0),
        ({"mid": "$ne"}, 0),
    ],
)
def test_visit_filters_select_exact_values(client, db, tenants, body, count):
    first, _, link = tenants
    reply = client.post(f"/api/v1/links/{first}/{link}/visits", headers=headers(db, first), json=body)
    assert len(reply.json()["visits"]) == count


def test_object_id_type_is_used_for_visitor_ids(client, db, tenants):
    first, _, link = tenants
    reply = client.post(f"/api/v1/links/{first}/{link}/visits", headers=headers(db, first), json={})
    assert ObjectId.is_valid(reply.json()["visits"][0]["visitor_id"])
