"""Exact CSV export and stable visitor anonymization over real HTTP."""

import csv
from datetime import datetime
from io import StringIO
from bson import ObjectId
import pytest
from tests.wire import isolated
from tests.sessions.test_identity_routes_http import authenticate, send
from tests.links.test_link_routes import link_servers, seed_link, seed_visits, LINK  # noqa: F401
from tests.organizations.test_org_routes import seed_orgs, ORG

PATH = f"/api/core/link/{LINK}/visits"
VISITOR = ObjectId("665300000000000000000501")
COLUMNS = [
    "link_id",
    "alias",
    "visitor_id",
    "mid",
    "uid",
    "user_agent",
    "referer",
    "state_code",
    "country_code",
    "time",
]


@pytest.fixture
def subjects(link_servers):
    with isolated(link_servers) as pair:
        yield pair


def seed_export(subjects):
    seed_visits(subjects)
    _client, db = subjects
    db.visitors.insert_one({"_id": VISITOR, "ip": "192.0.2.1"})


def test_export_includes_multiple_database_batches(subjects):
    seed_link(subjects)
    _, db = subjects
    db.visits.insert_many(
        {
            "link_id": LINK,
            "alias": "link-alias",
            "source_ip": "192.0.2.1",
            "time": datetime(2026, 1, 2),
            "uid": f"batch-{index}",
        }
        for index in range(600)
    )
    authenticate(subjects, "user")
    rows = read_csv(send(subjects, "GET", PATH, 200)[0])
    assert len(rows) == 601
    assert {row[4] for row in rows[1:]} == {f"batch-{index}" for index in range(600)}


DISPOSITION = 'attachment; filename="go-link-alias-visits.csv"'


def read_csv(reply, disposition=DISPOSITION):
    assert reply.headers["content-type"] == "text/csv"
    assert reply.headers["content-disposition"] == disposition
    assert "content-length" not in reply.headers
    return list(csv.reader(StringIO(reply.text)))


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_export_permissions(subjects, actor):
    seed_link(subjects)
    seed_export(subjects)
    authenticate(subjects, actor)
    status = 401 if actor is None else 200 if actor in ("user", "admin") else 403
    replies = send(subjects, "GET", PATH, status)
    if status == 200:
        for reply in replies:
            rows = read_csv(reply)
            assert rows[0] == COLUMNS
            assert len(rows) == 4
            assert all(row[2] == str(VISITOR) for row in rows[1:])
            assert "192.0.2.1" not in reply.text


@pytest.mark.parametrize("kind", ["empty", "missing", "deleted", "pixel", "viewer", "guest", "ignored-source"])
def test_export_legacy_and_methods(subjects, kind):
    changes = {"deleted": True} if kind == "deleted" else {"is_tracking_pixel_link": True} if kind == "pixel" else {}
    if kind == "viewer":
        changes = {"owner": {"type": "netid", "_id": "other"}, "viewers": [{"type": "netid", "_id": "DEV_USER"}]}
    if kind == "guest":
        seed_orgs(subjects)
        changes["owner"] = {"type": "org", "_id": ORG}
    if kind != "missing":
        seed_link(subjects, **changes)
    if kind == "ignored-source":
        seed_export(subjects)
    authenticate(subjects, "admin" if kind == "missing" else "guest" if kind == "guest" else "user")
    reply = send(subjects, "GET", PATH + "?source=missing&start_date=invalid", 200)[0]
    # A missing link has no alias to name the file after, so it falls back to the id.
    disposition = f'attachment; filename="go-{LINK}-visits.csv"' if kind == "missing" else DISPOSITION
    assert len(read_csv(reply, disposition)) == (4 if kind == "ignored-source" else 1)
    send(subjects, "HEAD", PATH, 200)
    send(subjects, "OPTIONS", PATH, 200)
    send(subjects, "POST", PATH, 405)
    send(subjects, "GET", "/api/core/link/bad/visits", 404)


def test_export_missing_document_is_forbidden_to_nonadmin(subjects):
    authenticate(subjects, "user")
    send(subjects, "GET", PATH, 403)


def test_export_exact_escaping_and_optional_fields(subjects):
    seed_link(subjects)
    _client, db = subjects
    db.visitors.insert_one({"_id": VISITOR, "ip": "192.0.2.1"})
    db.visits.insert_many(
        [
            {
                "link_id": LINK,
                "alias": 'alias,"quoted"\nnext',
                "source_ip": "192.0.2.1",
                "time": datetime(2026, 1, 2),
                "mid": "mail,one",
                "uid": 'user"two',
                "user_agent": "Agent\nline",
                "referer": "https://t.co/x",
                "country_code": "US",
                "state_code": "NJ",
            },
            {
                "link_id": LINK,
                "alias": "second",
                "source_ip": "192.0.2.1",
                "time": datetime(2026, 1, 3),
                "country_code": "CA",
                "state_code": "ON",
            },
        ]
    )
    authenticate(subjects, "user")
    reply = send(subjects, "GET", PATH, 200)[0]
    assert read_csv(reply) == [
        COLUMNS,
        [
            str(LINK),
            'alias,"quoted" next',
            str(VISITOR),
            "mail,one",
            'user"two',
            "Agent line",
            "Twitter",
            "NJ",
            "US",
            "2026-01-02T00:00:00+00:00",
        ],
        [str(LINK), "second", str(VISITOR), "", "", "Unknown", "Unknown", "Unknown", "CA", "2026-01-03T00:00:00+00:00"],
    ]


def canonical_csv(rows):
    output = StringIO()
    csv.writer(output).writerows(rows)
    return output.getvalue().encode()


def test_export_allocates_and_reuses_opaque_visitors(subjects):
    seed_link(subjects)
    _client, db = subjects
    db.visits.insert_many(
        [
            {"link_id": LINK, "alias": "alias", "time": datetime(2026, 1, 2), "source_ip": ip}
            for ip in ["192.0.2.101", "192.0.2.101", "192.0.2.102"]
        ]
    )
    authenticate(subjects, "user")
    client, db = subjects
    reply = client.get(PATH, headers={"X-Request-ID": "identity-route-parity"})
    assert reply.status_code == 200
    rows = read_csv(reply)
    assert canonical_csv(rows) == reply.content
    mapping = {str(doc["_id"]): doc["ip"] for doc in db.visitors.find()}
    assert len(mapping) == 2
    assert all(ObjectId.is_valid(value) for value in mapping)
    assert rows[1][2] == rows[2][2]
    assert rows[1][2] != rows[3][2]
    for row in rows[1:]:
        assert mapping[row[2]] in {"192.0.2.101", "192.0.2.102"}
        row[2] = "visitor-one" if mapping[row[2]] == "192.0.2.101" else "visitor-two"
    assert reply.headers["content-type"] == "text/csv"
    assert reply.headers["content-disposition"] == DISPOSITION
    assert "content-length" not in reply.headers
    assert reply.headers["x-request-id"] == "identity-route-parity"
    assert "set-cookie" not in reply.headers
    assert client.get(PATH).content == reply.content
    assert db.visitors.count_documents({}) == 2
    assert "192.0.2.101" not in reply.text
    assert "192.0.2.102" not in reply.text
    send(subjects, "OPTIONS", PATH, 200)


def test_export_head_does_not_allocate_visitor(subjects):
    seed_link(subjects)
    seed_visits(subjects)
    authenticate(subjects, "user")
    send(subjects, "HEAD", PATH, 200)
    assert all((subjects[1].visitors.count_documents({}) == 0,))
