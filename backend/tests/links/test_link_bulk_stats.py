"""Bulk statistics CSV export over real HTTP: access, sections, dates and CSV safety."""

import csv
import re
from datetime import datetime
from io import StringIO
import pytest
from tests.wire import isolated
from tests.sessions.test_identity_routes_http import authenticate, send
from tests.links.test_link_routes import link_servers, seed_link, seed_visits, LINK, MISSING_LINK  # noqa: F401
from tests.links.test_link_bulk import SECOND

PATH = "/api/core/link/stats_bulk"
ALL = ["summary", "visits", "unique-visitors", "first-time-visits", "locations", "browsers", "platforms", "referrers"]
FILENAME = re.compile(r'attachment; filename="go-\d{8}-bulk-statistics\.csv"')


@pytest.fixture
def subjects(link_servers):
    with isolated(link_servers) as pair:
        yield pair


def seed(subjects, **changes):
    seed_link(subjects, **changes)
    seed_link(subjects, **{**changes, "_id": SECOND, "alias": "second-link", "title": "=SUM(1)"})
    seed_visits(subjects)
    _client, db = subjects
    db.visits.insert_one(
        {
            "link_id": SECOND,
            "alias": "second-link",
            "tracking_id": "three",
            "time": datetime(2026, 2, 3),
            "source_ip": "192.0.2.9",
            "user_agent": "Mozilla/5.0 (Macintosh) Safari/605.1.15",
            "referer": "http://=1+2/",
        }
    )


def export(subjects, status=200, **body):
    return send(subjects, "POST", PATH, status, json={"link_ids": [str(LINK), str(SECOND)], "sections": ALL, **body})[0]


def table(reply):
    assert reply.headers["content-type"] == "text/csv"
    assert FILENAME.fullmatch(reply.headers["content-disposition"])
    whole = list(csv.reader(StringIO(reply.text)))
    assert whole[0] == ["link_id", "alias", "section", "name", "value"]
    return whole[1:]


def period(reply):
    """The file-level rows naming the period every visit statistic covers."""
    return [row[3:] for row in table(reply)[:3] if row[:3] == ["", "", "period"]]


def rows(reply):
    """The per-link rows, after the three period rows."""
    return table(reply)[3:]


def test_owner_exports_every_section_for_each_link(subjects):
    seed(subjects)
    authenticate(subjects, "user")
    reply = export(subjects)
    first = [row[2:] for row in rows(reply) if row[0] == str(LINK)]
    # Seeded visits are at 2026-01-02T00:00Z: Jan 1 in Eastern time. Totals are counted from the visits in the
    # period (all time here), not the link's stored counters (5 and 2).
    assert first == [
        ["summary", "title", "Link title"],
        ["summary", "destination", "https://example.com/path"],
        ["summary", "created", "2026-01-01T00:00:00+00:00"],
        ["summary", "total_visits", "3"],
        ["summary", "unique_visits", "2"],
        ["visits", "2026-01-01", "3"],
        ["unique-visitors", "2026-01-01", "2"],
        ["first-time-visits", "2026-01-01", "2"],
        ["country", "US", "2"],
        ["country", "CA", "1"],
        ["us-state", "NJ", "2"],
        ["browser", "Firefox", "3"],
        ["platform", "Unknown", "3"],
        ["referrer", "Unknown", "3"],
    ]
    linked = rows(reply)
    assert {row[1] for row in linked} == {"link-alias", "second-link"}
    # Links stay in the requested order.
    assert [row[0] for row in linked] == sorted((row[0] for row in linked), key=[str(LINK), str(SECOND)].index)
    found = period(reply)
    assert found[0] == ["from", "all time"]
    assert found[1][0] == "to"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", found[1][1])
    assert found[2] == ["timezone", "America/New_York"]


def test_formula_like_values_are_neutralized(subjects):
    seed(subjects)
    authenticate(subjects, "user")
    second = [row[2:] for row in rows(export(subjects)) if row[0] == str(SECOND)]
    assert ["summary", "title", "'=SUM(1)"] in second
    assert ["referrer", "'=1+2", "1"] in second
    assert not any(cell.startswith("=") for row in second for cell in row)


def test_sections_limit_rows(subjects):
    seed(subjects)
    authenticate(subjects, "user")
    table = rows(export(subjects, sections=["browsers", "summary"]))
    assert {row[2] for row in table} == {"summary", "browser"}


def test_date_range_applies_to_every_visit_statistic(subjects):
    seed(subjects)
    authenticate(subjects, "user")
    # Feb 1 to Mar 1, Eastern. Only SECOND's visit (2026-02-03T00:00Z, Feb 2 Eastern) is inside.
    reply = export(subjects, start_date="2026-02-01T00:00:00-05:00", end_date="2026-03-01T23:59:59.999-05:00")
    assert period(reply) == [["from", "2026-02-01"], ["to", "2026-03-01"], ["timezone", "America/New_York"]]
    # Title, destination and created date describe the link, not the period, so they're left out here.
    by_link = {
        link: [
            row[2:] for row in rows(reply) if row[0] == str(link) and row[3] not in ("title", "destination", "created")
        ]
        for link in (LINK, SECOND)
    }
    assert by_link[LINK] == [["summary", "total_visits", "0"], ["summary", "unique_visits", "0"]]
    assert by_link[SECOND] == [
        ["summary", "total_visits", "1"],
        ["summary", "unique_visits", "1"],
        ["visits", "2026-02-02", "1"],
        ["unique-visitors", "2026-02-02", "1"],
        ["first-time-visits", "2026-02-02", "1"],
        ["browser", "Safari", "1"],
        ["platform", "Mac", "1"],
        ["referrer", "'=1+2", "1"],
    ]


@pytest.mark.parametrize("actor", ["viewer", "editor", "admin"])
def test_viewers_editors_and_admins_may_export(subjects, actor):
    acl = [{"type": "netid", "_id": "DEV_FACSTAFF"}]
    owner = {"type": "netid", "_id": "someone-else"}
    seed(
        subjects,
        owner=owner,
        **({"viewers": acl} if actor == "viewer" else {"editors": acl} if actor == "editor" else {}),
    )
    authenticate(subjects, "admin" if actor == "admin" else "facstaff")
    assert {row[0] for row in rows(export(subjects))} == {str(LINK), str(SECOND)}


def test_links_the_user_cannot_view_are_refused(subjects):
    seed(subjects)
    _client, db = subjects
    db.urls.update_one({"_id": SECOND}, {"$set": {"owner": {"type": "netid", "_id": "someone-else"}}})
    authenticate(subjects, "user")
    ids = [str(LINK), str(SECOND), str(MISSING_LINK)]
    reply = send(subjects, "POST", PATH, 403, json={"link_ids": ids, "sections": ALL})[0]
    assert reply.json() == {"errors": ["Unable to export one or more links."], "failed_ids": ids[1:]}


@pytest.mark.parametrize("actor", ["facstaff", "admin"])
def test_deleted_links_are_exportable_only_by_admins(subjects, actor):
    # GET /link/{id} hides a deleted link from its former viewers; the export, which includes its title and
    # destination, must too.
    seed(subjects, owner={"type": "netid", "_id": "someone-else"}, viewers=[{"type": "netid", "_id": "DEV_FACSTAFF"}])
    _client, db = subjects
    db.urls.update_one({"_id": SECOND}, {"$set": {"deleted": True}})
    authenticate(subjects, actor)
    if actor == "admin":
        assert {row[0] for row in rows(export(subjects))} == {str(LINK), str(SECOND)}
    else:
        reply = export(subjects, 403)
        assert reply.json() == {"errors": ["Unable to export one or more links."], "failed_ids": [str(SECOND)]}


def test_anonymous_users_are_refused(subjects):
    seed(subjects)
    export(subjects, 401)


@pytest.mark.parametrize(
    "body",
    [
        {"link_ids": [f"{index:024x}" for index in range(1001)]},
        {"link_ids": ["not-an-id"]},
        {"link_ids": []},
        {"sections": []},
        {"sections": ["raw-visits"]},
        {"start_date": "not-a-date"},
        {"start_date": "2026-03-01T00:00:00Z", "end_date": "2026-02-01T00:00:00Z"},
    ],
)
def test_invalid_requests_are_rejected(subjects, body):
    seed(subjects)
    authenticate(subjects, "user")
    export(subjects, 400, **body)
