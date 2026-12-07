"""Administrative analytics contract over HTTP."""

import pytest
from tests.wire import isolated
from tests.sessions.test_identity_routes_http import authenticate, send
from tests.links.test_link_routes import link_servers  # noqa: F401

ENDPOINT = "/api/core/admin/stats/endpoint"


@pytest.fixture
def subjects(link_servers):
    with isolated(link_servers) as pair:
        yield pair


def authenticate_for_stats(subjects, actor):
    authenticate(subjects, actor)
    # Exclude the developer-login request used to establish the test session.
    _client, db = subjects
    db.endpoint_statistics.delete_many({"endpoint": {"$regex": r"^devlogins\."}})


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_endpoint_statistics_permissions_and_current_request(subjects, actor):
    authenticate_for_stats(subjects, actor)
    status = 401 if actor is None else 200 if actor == "admin" else 403
    reply = send(subjects, "GET", ENDPOINT, status)[0]
    if status == 200:
        assert reply.json() == {
            "stats": [{"endpoint": "admin.get_endpoint_stats", "total_visits": 1, "unique_visits": 1}]
        }


def test_endpoint_statistics_groups_order_and_exclusions(subjects):
    excluded = ["shrunk.render_index", "shrunk.render_login", "sso_login", "static", "redirect_link", "error"]
    _client, db = subjects
    db.endpoint_statistics.insert_many(
        [
            {"endpoint": "z-last", "netid": "one", "count": 3},
            {"endpoint": "a-first", "netid": "one", "count": 2},
            {"endpoint": "a-first", "netid": None, "count": 5},
            *[{"endpoint": name, "netid": None, "count": 100} for name in excluded],
        ]
    )
    authenticate_for_stats(subjects, "admin")
    expected = [
        {"endpoint": "a-first", "total_visits": 7, "unique_visits": 2},
        {"endpoint": "admin.get_endpoint_stats", "total_visits": 1, "unique_visits": 1},
        {"endpoint": "z-last", "total_visits": 3, "unique_visits": 1},
    ]
    send(subjects, "GET", ENDPOINT, 200, expected={"stats": expected})
    expected[1]["total_visits"] = 2
    send(subjects, "GET", ENDPOINT, 200, expected={"stats": expected})


def test_endpoint_statistics_anonymous_failure_counts_and_methods(subjects):
    send(subjects, "GET", ENDPOINT, 401)
    send(subjects, "POST", ENDPOINT, 405)
    send(subjects, "GET", "/api/core/no-such-stat", 404)
    send(subjects, "OPTIONS", ENDPOINT, 200)
    authenticate_for_stats(subjects, "admin")
    send(
        subjects,
        "GET",
        ENDPOINT,
        200,
        expected={"stats": [{"endpoint": "admin.get_endpoint_stats", "total_visits": 3, "unique_visits": 2}]},
    )
    send(subjects, "HEAD", ENDPOINT, 200)
    send(
        subjects,
        "GET",
        ENDPOINT,
        200,
        expected={"stats": [{"endpoint": "admin.get_endpoint_stats", "total_visits": 5, "unique_visits": 2}]},
    )


OVERVIEW = "/api/core/admin/stats/overview"


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_overview_permissions(subjects, actor):
    authenticate_for_stats(subjects, actor)
    status = 401 if actor is None else 200 if actor == "admin" else 403
    reply = send(subjects, "POST", OVERVIEW, status, json={})[0]
    if status == 200:
        assert reply.json() == {"links": 0, "visits": 0, "users": 1}


def seed_overview(subjects):
    from datetime import datetime

    _client, db = subjects
    db.urls.insert_many(
        [
            {
                "alias": f"count-{i}",
                "deleted": i == 1,
                "is_tracking_pixel_link": i == 2,
                **({"timeCreated": datetime(2026, 1, i + 1)} if i < 3 else {}),
            }
            for i in range(4)
        ]
    )
    db.visits.insert_many([{"time": datetime(2026, 1, 2)}, {"time": datetime(2026, 1, 3)}, {}])
    db.users.insert_many([{"netid": "DEV_ONE", "roles": []}, {"netid": "DEV_TWO", "roles": []}])
    db.grants.insert_many(
        [
            {"entity": entity, "role": role}
            for entity, role in [
                ("DEV_ONE", "facstaff"),
                ("DEV_ONE", "power_user"),
                ("DEV_TWO", "blacklisted"),
                ("example.com", "blocked_url"),
                ("DEV_THREE", "guest"),
            ]
        ]
    )


@pytest.mark.parametrize(
    ("body", "links", "visits", "users"),
    [
        ({}, 4, 3, 3),
        ({"range": {"begin": "2026-01-02", "end": "2026-01-02"}}, 1, 1, 2),
        ({"range": {"begin": "2026-01-01T00:00:00Z", "end": "2026-01-03T00:00:00Z"}}, 3, 2, 2),
        ({"range": {"begin": "2026-01-01T19:00:00-05:00", "end": "2026-01-02T00:00:00"}}, 1, 1, 2),
        ({"range": {"begin": "2026-01-03", "end": "2026-01-02"}}, 0, 0, 2),
        ({"range": {"begin": "2030-01-01", "end": "2030-01-02"}}, 0, 0, 2),
    ],
)
def test_overview_counts_and_inclusive_ranges(subjects, body, links, visits, users):
    authenticate_for_stats(subjects, "admin")
    seed_overview(subjects)
    before = [list(subjects[1].urls.find())]
    send(subjects, "POST", OVERVIEW, 200, json=body, expected={"links": links, "visits": visits, "users": users})
    assert all((list(subjects[1].urls.find()) == before[0],))


@pytest.mark.parametrize(
    "body",
    [
        [],
        {"extra": True},
        {"range": None},
        {"range": {}},
        {"range": {"begin": "invalid", "end": "2026-01-01"}},
        {"range": {"begin": "2026-01-01", "end": "2026-01-02", "extra": True}},
    ],
)
def test_overview_schema_before_auth(subjects, body):
    send(subjects, "POST", OVERVIEW, 400, json=body)


def test_overview_methods(subjects):
    send(subjects, "OPTIONS", OVERVIEW, 200)
    send(subjects, "GET", OVERVIEW, 405)
