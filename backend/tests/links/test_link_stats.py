"""Link analytics contract over HTTP."""

import pytest
from tests.wire import isolated
from tests.sessions.test_identity_routes_http import authenticate, send
from tests.links.test_link_routes import link_servers, seed_link, seed_visits, LINK, MISSING_LINK  # noqa: F401
from tests.organizations.test_org_routes import seed_orgs, ORG

BASE = f"/api/core/link/{LINK}"


@pytest.fixture
def subjects(link_servers):
    with isolated(link_servers) as pair:
        yield pair


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_overall_permissions(subjects, actor):
    seed_link(subjects)
    seed_visits(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 200 if actor in ("user", "admin") else 403
    send(
        subjects,
        "GET",
        BASE + "/stats",
        status,
        expected={"total_visits": 5, "unique_visits": 2} if status == 200 else None,
    )


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("", (5, 2)),
        ("?source=mail", (2, 1)),
        ("?source=web", (1, 1)),
        ("?source=missing", (0, 0)),
        ("?source=", (5, 2)),
        ("?source=mail&source=web", (2, 1)),
    ],
)
def test_overall_sources(subjects, query, expected):
    seed_link(subjects)
    seed_visits(subjects)
    authenticate(subjects, "user")
    send(
        subjects,
        "GET",
        BASE + "/stats" + query,
        200,
        expected={"total_visits": expected[0], "unique_visits": expected[1]},
    )
    if not query:
        replies = send(subjects, "HEAD", BASE + "/stats", 200)
        assert all(reply.content == b"" for reply in replies)


@pytest.mark.parametrize("kind", ["viewer", "org-viewer", "org-member", "guest", "deleted", "missing-unique", "pixel"])
def test_overall_membership_and_legacy_data(subjects, kind):
    seed_orgs(subjects)
    changes = {}
    if kind == "viewer":
        changes = {"owner": {"type": "netid", "_id": "other"}, "viewers": [{"type": "netid", "_id": "DEV_USER"}]}
    if kind == "org-viewer":
        changes = {"owner": {"type": "netid", "_id": "other"}, "viewers": [{"type": "org", "_id": ORG}]}
    if kind in ("org-member", "guest"):
        changes["owner"] = {"type": "org", "_id": ORG}
    if kind == "deleted":
        changes["deleted"] = True
    if kind == "pixel":
        changes["is_tracking_pixel_link"] = True
    seed_link(subjects, **changes)
    if kind == "missing-unique":
        _client, db = subjects
        db.urls.update_one({"_id": LINK}, {"$unset": {"unique_visits": ""}})
    authenticate(subjects, "guest" if kind == "guest" else "user")
    send(
        subjects,
        "GET",
        BASE + "/stats",
        200,
        expected={"total_visits": 5, "unique_visits": 0 if kind == "missing-unique" else 2},
    )


@pytest.mark.parametrize(("actor", "status"), [("user", 403), ("admin", 500)])
def test_overall_missing_and_methods(subjects, actor, status):
    authenticate(subjects, actor)
    send(subjects, "GET", f"/api/core/link/{MISSING_LINK}/stats", status)
    send(subjects, "GET", "/api/core/link/bad/stats", 404)
    send(subjects, "OPTIONS", BASE + "/stats", 200)
    send(subjects, "POST", BASE + "/stats", 405)


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_browser_permissions(subjects, actor):
    seed_link(subjects)
    seed_visits(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 200 if actor in ("user", "admin") else 403
    reply = send(subjects, "GET", BASE + "/stats/browser", status)[0]
    if status == 200:
        assert sum(row["y"] for row in reply.json()["browsers"]) == 3


@pytest.mark.parametrize(
    ("query", "count"),
    [
        ("", 3),
        ("?source=mail", 2),
        ("?source=web", 1),
        ("?source=missing", 0),
        ("?source=", 0),
        ("?source=mail&source=web", 2),
    ],
)
def test_browser_sources(subjects, query, count):
    seed_link(subjects)
    seed_visits(subjects)
    authenticate(subjects, "user")
    reply = send(subjects, "GET", BASE + "/stats/browser" + query, 200)[0]
    for key in ("browsers", "platforms", "referers"):
        assert sum(row["y"] for row in reply.json()[key]) == count


@pytest.mark.parametrize("kind", ["empty", "missing", "deleted", "pixel", "viewer", "guest", "diverse"])
def test_browser_legacy_and_missing_data(subjects, kind):
    changes = {"deleted": True} if kind == "deleted" else {"is_tracking_pixel_link": True} if kind == "pixel" else {}
    if kind == "viewer":
        changes = {"owner": {"type": "netid", "_id": "other"}, "viewers": [{"type": "netid", "_id": "DEV_USER"}]}
    if kind == "guest":
        seed_orgs(subjects)
        changes["owner"] = {"type": "org", "_id": ORG}
    if kind != "missing":
        seed_link(subjects, **changes)
    if kind == "diverse":
        _client, db = subjects
        db.visits.insert_many(
            [
                {"link_id": LINK, "user_agent": agent, "referer": referer}
                for agent, referer in [
                    (None, None),
                    ("", "http://[bad"),
                    ("Firefox/125.0", "https://t.co/path"),
                    ("Vivaldi OpenBSD", "https://www.facebook.com/a"),
                ]
            ]
        )
    authenticate(subjects, "admin" if kind == "missing" else "guest" if kind == "guest" else "user")
    reply = send(subjects, "GET", BASE + "/stats/browser", 200)[0]
    if kind != "diverse":
        assert reply.json() == {"browsers": [], "platforms": [], "referers": []}
    else:
        assert {row["name"] for row in reply.json()["referers"]} == {"Unknown", "Twitter", "Facebook"}
    send(subjects, "HEAD", BASE + "/stats/browser", 200)
    send(subjects, "OPTIONS", BASE + "/stats/browser", 200)
    send(subjects, "POST", BASE + "/stats/browser", 405)
    send(subjects, "GET", "/api/core/link/bad/stats/browser", 404)


def test_browser_top_five_groups(subjects):
    seed_link(subjects)
    _client, db = subjects
    db.visits.insert_many(
        [
            {"link_id": LINK, "referer": f"https://site{i}.test/path", "user_agent": "Firefox/125.0"}
            for i in range(7)
            for _ in range(8 - i)
        ]
    )
    authenticate(subjects, "user")
    reply = send(subjects, "GET", BASE + "/stats/browser", 200)[0]
    assert reply.json()["referers"] == [{"name": f"site{i}.test", "y": 8 - i} for i in range(5)]


def test_browser_stats_aggregate_across_batches(subjects):
    seed_link(subjects)
    _, db = subjects
    db.visits.insert_many(
        {"link_id": LINK, "source": "mail", "referer": "https://t.co/path", "user_agent": "Firefox/125.0"}
        for _ in range(600)
    )
    authenticate(subjects, "user")
    result = send(subjects, "GET", BASE + "/stats/browser?source=mail", 200)[0].json()
    assert result["referers"] == [{"name": "Twitter", "y": 600}]
    assert sum(row["y"] for row in result["browsers"]) == 600
    assert sum(row["y"] for row in result["platforms"]) == 600


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_geoip_permissions(subjects, actor):
    seed_link(subjects)
    seed_visits(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 200 if actor in ("user", "admin") else 403
    reply = send(subjects, "GET", BASE + "/stats/geoip", status)[0]
    if status == 200:
        assert reply.json()["us"] == [{"code": "NJ", "value": 2}]
        assert {row["code"]: row["value"] for row in reply.json()["world"]} == {"US": 2, "CA": 1}


@pytest.mark.parametrize(
    ("query", "world", "us"),
    [
        ("", 3, 2),
        ("?source=mail", 2, 2),
        ("?source=web", 1, 0),
        ("?source=missing", 0, 0),
        ("?source=", 3, 2),
        ("?source=mail&source=web", 2, 2),
    ],
)
def test_geoip_sources(subjects, query, world, us):
    seed_link(subjects)
    seed_visits(subjects)
    authenticate(subjects, "user")
    reply = send(subjects, "GET", BASE + "/stats/geoip" + query, 200)[0]
    assert sum(row["value"] for row in reply.json()["world"]) == world
    assert sum(row["value"] for row in reply.json()["us"]) == us


@pytest.mark.parametrize("kind", ["empty", "missing", "deleted", "pixel", "viewer", "guest", "nulls"])
def test_geoip_legacy_and_missing_data(subjects, kind):
    changes = {"deleted": True} if kind == "deleted" else {"is_tracking_pixel_link": True} if kind == "pixel" else {}
    if kind == "viewer":
        changes = {"owner": {"type": "netid", "_id": "other"}, "viewers": [{"type": "netid", "_id": "DEV_USER"}]}
    if kind == "guest":
        seed_orgs(subjects)
        changes["owner"] = {"type": "org", "_id": ORG}
    if kind != "missing":
        seed_link(subjects, **changes)
    if kind == "nulls":
        _client, db = subjects
        db.visits.insert_many(
            [
                {"link_id": LINK, **location}
                for location in [
                    {},
                    {"country_code": None, "state_code": "NJ"},
                    {"country_code": "US"},
                    {"country_code": "US", "state_code": None},
                    {"country_code": "CA", "state_code": "ON"},
                    {"country_code": "US", "state_code": "NJ"},
                ]
            ]
        )
    authenticate(subjects, "admin" if kind == "missing" else "guest" if kind == "guest" else "user")
    reply = send(subjects, "GET", BASE + "/stats/geoip", 200)[0]
    if kind == "nulls":
        assert reply.json()["us"] == [{"code": "NJ", "value": 1}]
        assert {row["code"]: row["value"] for row in reply.json()["world"]} == {"US": 3, "CA": 1}
    else:
        assert reply.json() == {"us": [], "world": []}
    send(subjects, "HEAD", BASE + "/stats/geoip", 200)
    send(subjects, "OPTIONS", BASE + "/stats/geoip", 200)
    send(subjects, "POST", BASE + "/stats/geoip", 405)
    send(subjects, "GET", "/api/core/link/bad/stats/geoip", 404)


DAILY = BASE + "/stats/visits"
# Seeded visits are at 2026-01-02T00:00Z, which is the evening of Jan 1 in Eastern time, the reporting calendar.
DAY = {"year": 2026, "month": 1, "day": 1}


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_daily_permissions(subjects, actor):
    seed_link(subjects)
    seed_visits(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 200 if actor in ("user", "admin") else 403
    send(
        subjects,
        "GET",
        DAILY,
        status,
        expected={"visits": [{"_id": DAY, "all_visits": 3, "first_time_visits": 2, "unique_visits": 2}]}
        if status == 200
        else None,
    )


@pytest.mark.parametrize(
    ("query", "all_visits", "first_visits"),
    [
        ("", 3, 2),
        ("?source=mail", 2, 1),
        ("?source=web", 1, 1),
        ("?source=missing", 0, 0),
        ("?source=", 3, 2),
        ("?source=mail&source=web", 2, 1),
    ],
)
def test_daily_sources(subjects, query, all_visits, first_visits):
    seed_link(subjects)
    seed_visits(subjects)
    authenticate(subjects, "user")
    send(
        subjects,
        "GET",
        DAILY + query,
        200,
        expected={
            # Every seeded visitor's visits fall on one day, so first-time and unique visitors match here.
            "visits": [
                {"_id": DAY, "all_visits": all_visits, "first_time_visits": first_visits, "unique_visits": first_visits}
            ]
            if all_visits
            else []
        },
    )


@pytest.mark.parametrize(
    ("params", "status", "count"),
    [
        ({"start_date": "2026-01-02", "end_date": "2026-01-02"}, 200, 3),
        ({"start_date": "2026-01-02T00:00:01", "end_date": "2026-01-03"}, 200, 0),
        ({"end_date": "2026-01-01T23:59:59Z"}, 200, 0),
        ({"start_date": "2026-01-02"}, 200, 3),
        ({"end_date": "2026-01-03"}, 200, 3),
        ({"start_date": "2026-01-02T00:00:00Z", "end_date": "2026-01-03T00:00:00Z"}, 200, 3),
        ({"start_date": "2026-01-01T19:00:00-05:00", "end_date": "2026-01-02T00:00:00"}, 200, 3),
        ({"start_date": "2026-01-03", "end_date": "2026-01-02"}, 400, 0),
        ({"start_date": "invalid"}, 400, 0),
        ({"end_date": "invalid"}, 400, 0),
        ({"end_date": "0001-01-01"}, 400, 0),
    ],
)
def test_daily_date_bounds(subjects, params, status, count):
    seed_link(subjects)
    seed_visits(subjects)
    authenticate(subjects, "user")
    replies = send(subjects, "GET", DAILY, status, params=params)
    if status == 200:
        assert sum(row["all_visits"] for row in replies[0].json()["visits"]) == count
    if status == 400:
        error = replies[0].json()["error"]
        if params == {"start_date": "2026-01-03", "end_date": "2026-01-02"}:
            assert error["code"] == "INVALID_DATE_RANGE"
            assert error["fields"] == {"start_date": "Choose a date before the end date."}
        else:
            assert error["code"] == "INVALID_DATE"


@pytest.mark.parametrize("kind", ["empty", "missing", "deleted", "pixel", "viewer", "guest"])
def test_daily_legacy_and_methods(subjects, kind):
    changes = {"deleted": True} if kind == "deleted" else {"is_tracking_pixel_link": True} if kind == "pixel" else {}
    if kind == "viewer":
        changes = {"owner": {"type": "netid", "_id": "other"}, "viewers": [{"type": "netid", "_id": "DEV_USER"}]}
    if kind == "guest":
        seed_orgs(subjects)
        changes["owner"] = {"type": "org", "_id": ORG}
    if kind != "missing":
        seed_link(subjects, **changes)
    authenticate(subjects, "admin" if kind == "missing" else "guest" if kind == "guest" else "user")
    send(subjects, "GET", DAILY, 200, expected={"visits": []})
    send(subjects, "HEAD", DAILY, 200)
    send(subjects, "OPTIONS", DAILY, 200)
    send(subjects, "POST", DAILY, 405)
    send(subjects, "GET", "/api/core/link/bad/stats/visits", 404)


def test_daily_recent_utc_default_and_chronology(subjects):
    from datetime import datetime, timedelta, timezone

    seed_link(subjects)
    recent = datetime.now(timezone.utc) - timedelta(minutes=30)
    _client, db = subjects
    db.visits.insert_many(
        [
            {"link_id": LINK, "tracking_id": tracking, "time": time}
            for tracking, time in [
                ("recent", recent),
                ("repeat", recent - timedelta(days=1)),
                ("repeat", recent),
                ("old", recent - timedelta(days=366)),
            ]
        ]
    )
    authenticate(subjects, "user")
    reply = send(subjects, "GET", DAILY, 200)[0]
    rows = reply.json()["visits"]
    assert sum(row["all_visits"] for row in rows) == 3
    assert sum(row["first_time_visits"] for row in rows) == 2
    assert [(row["_id"]["year"], row["_id"]["month"], row["_id"]["day"]) for row in rows] == sorted(
        (row["_id"]["year"], row["_id"]["month"], row["_id"]["day"]) for row in rows
    )


def test_visitor_seen_before_the_range_is_unique_but_not_first_time(subjects):
    from datetime import datetime

    seed_link(subjects)
    seed_visits(subjects)
    _client, db = subjects
    db.visits.insert_one({"link_id": LINK, "tracking_id": "one", "time": datetime(2026, 1, 1), "source": "mail"})
    authenticate(subjects, "user")
    send(
        subjects,
        "GET",
        DAILY,
        200,
        params={"start_date": "2026-01-02", "end_date": "2026-01-02", "source": "mail"},
        # "one" first visited before the range, so they're returning, not first-time.
        expected={"visits": [{"_id": DAY, "all_visits": 2, "first_time_visits": 0, "unique_visits": 1}]},
    )
