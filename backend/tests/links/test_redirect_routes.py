"""Redirect and tracking delivery contracts over real HTTP."""

from datetime import datetime, timezone
import pytest
from tests.wire import isolated
from tests.helpers import wait_for_visit_count
from tests.sessions.test_identity_routes_http import authenticate, send
from tests.links.test_link_routes import link_servers, seed_link, LINK  # noqa: F401


@pytest.fixture
def subjects(link_servers):
    with isolated(link_servers) as pair:
        yield pair


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_root_dashboard_redirect(subjects, actor):
    authenticate(subjects, actor)
    replies = send(subjects, "GET", "/", 302)
    assert all(reply.headers["location"] == "/app/" for reply in replies)
    assert all((subjects[1].visits.count_documents({}) == subjects[1].tracking_ids.count_documents({}) == 0,))


def test_root_redirect_query_host_and_methods(subjects):
    replies = send(subjects, "GET", "/?ignored=one", 302, headers={"Host": "custom.example.test"})
    assert all(reply.headers["location"] == "/app/" for reply in replies)
    replies = send(subjects, "HEAD", "/", 302)
    assert all(reply.content == b"" for reply in replies)
    assert all(reply.headers["location"] == "/app/" for reply in replies)
    send(subjects, "OPTIONS", "/", 200)
    send(subjects, "POST", "/", 405)


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_manage_redirect_permissions_and_location(subjects, actor):
    seed_link(subjects)
    authenticate(subjects, actor)
    replies = send(subjects, "GET", "/link-alias/manage", 302)
    assert all(reply.headers["location"] == f"/app/links/{LINK}" for reply in replies)
    assert all((subjects[1].visits.count_documents({}) == subjects[1].tracking_ids.count_documents({}) == 0,))


@pytest.mark.parametrize(
    ("kind", "alias", "status"),
    [
        ("normal", "LINK-ALIAS", 302),
        ("normal", "missing", 404),
        ("deleted", "link-alias", 404),
        ("expired", "link-alias", 302),
        ("pixel", "link-alias", 302),
        ("custom-domain", "link-alias", 302),
        ("legacy-case", "LegacyAlias", 302),
        ("legacy-case", "LEGACYALIAS", 404),
        ("who", "who-protected", 302),
    ],
)
def test_manage_alias_fallback_and_legacy_data(subjects, kind, alias, status):
    from datetime import datetime

    changes = (
        {"deleted": True}
        if kind == "deleted"
        else {"expiration_time": datetime(2020, 1, 1)}
        if kind == "expired"
        else {"is_tracking_pixel_link": True}
        if kind == "pixel"
        else {"domain": "custom"}
        if kind == "custom-domain"
        else {"alias": "LegacyAlias"}
        if kind == "legacy-case"
        else {"alias": "who-protected"}
        if kind == "who"
        else {}
    )
    seed_link(subjects, **changes)
    replies = send(subjects, "GET", f"/{alias}/manage?source=qr", status, headers={"Host": "wrong.example.test"})
    if status == 302:
        assert all(reply.headers["location"] == f"/app/links/{LINK}" for reply in replies)
    else:
        assert all(reply.json() == {"message": "Link not found"} for reply in replies)
    assert all((subjects[1].visits.count_documents({}) == subjects[1].tracking_ids.count_documents({}) == 0,))


def test_manage_redirect_head_options_and_wrong_methods(subjects):
    seed_link(subjects)
    replies = send(subjects, "HEAD", "/link-alias/manage", 302)
    assert all(reply.content == b"" for reply in replies)
    assert all(reply.headers["location"] == f"/app/links/{LINK}" for reply in replies)
    send(subjects, "OPTIONS", "/link-alias/manage", 200)
    send(subjects, "POST", "/link-alias/manage", 405)


COOKIE = "665200000000000000000501"
COOKIE_HEADER = f"shrunkid={COOKIE}; HttpOnly; Max-Age=31536000; Path=/; SameSite=lax"


def existing_tracking(subjects):
    client, _db = subjects
    client.cookies.set("shrunkid", COOKIE)


def visit_records(subjects, count, *, since, cookie=COOKIE, unique=1, source_ip="127.0.0.1"):
    records = []
    _client, db = subjects
    wait_for_visit_count(db, LINK, count)
    link = db.urls.find_one({"_id": LINK})
    assert link["visits"] == 5 + count
    assert link["unique_visits"] == 2 + unique
    visits = list(db.visits.find({"link_id": LINK}))
    assert len(visits) == count
    normalized = []
    for visit in visits:
        assert since <= visit.pop("time") <= datetime.now(timezone.utc).replace(tzinfo=None)
        assert db.visits.find_one({"_id": visit.pop("_id")}) is not None
        assert visit["tracking_id"] == cookie
        assert visit["source_ip"] == source_ip
        assert visit["state_code"] is None
        assert visit["country_code"] is None
        normalized.append(visit)
    records.append(normalized)
    return records[0]


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_shortened_link_redirect_permissions_and_repeat_tracking(subjects, actor):
    started_at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    seed_link(subjects)
    authenticate(subjects, actor)
    existing_tracking(subjects)
    for count in (1, 2):
        replies = send(subjects, "GET", "/link-alias", 302, expected_cookie=COOKIE_HEADER)
        assert all(reply.headers["location"] == "https://example.com/path" for reply in replies)
        visit_records(subjects, count, since=started_at)
    assert all((subjects[1].tracking_ids.count_documents({}) == 0,))


@pytest.mark.parametrize(
    ("query", "location", "tracking"),
    [
        (
            "?foo=one&mid=mail&uid=user&source=qr",
            "https://example.com/path?foo=one",
            {"mid": "mail", "uid": "user", "source": "qr"},
        ),
        ("?source=mail&foo=one", "https://example.com/path?foo=one", {}),
        ("?mid=&uid=&foo=", "https://example.com/path", {}),
        ("?foo=one&foo=two&uid=one&uid=two", "https://example.com/path?foo=two", {"uid": "two"}),
        ("?mid=mail&amp;foo=two", "https://example.com/path?foo=two", {"mid": "mail"}),
        ("?foo=%E2%9C%93&space=a+b", "https://example.com/path?foo=%E2%9C%93&space=a+b", {}),
        ("?source=qr", "https://example.com/path", {"source": "qr"}),
    ],
)
def test_shortened_link_query_forwarding_and_tracking_fields(subjects, query, location, tracking):
    started_at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    seed_link(subjects)
    existing_tracking(subjects)
    replies = send(
        subjects,
        "GET",
        "/link-alias" + query,
        302,
        expected_cookie=COOKIE_HEADER,
        headers={"User-Agent": "Test Agent", "Referer": "https://example.test/from", "X-Forwarded-For": "198.51.100.1"},
    )
    assert all(reply.headers["location"] == location for reply in replies)
    row = visit_records(subjects, 1, source_ip="198.51.100.1", since=started_at)[0]
    assert {key: row[key] for key in ("mid", "uid", "source") if key in row} == tracking
    assert row["user_agent"] == "Test Agent"
    assert row["referer"] == "https://example.test/from"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://example.com/path?existing=1", "https://example.com/path?existing=1&foo=one"),
        ("example.com/path", "http://example.com/path?foo=one"),
        ("https://example.com/path#fragment", "https://example.com/path#fragment?foo=one"),
    ],
)
def test_shortened_link_destination_query_scheme_and_fragment(subjects, url, expected):
    started_at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    seed_link(subjects, long_url=url)
    existing_tracking(subjects)
    replies = send(subjects, "GET", "/link-alias?foo=one", 302, expected_cookie=COOKIE_HEADER)
    assert all(reply.headers["location"] == expected for reply in replies)
    visit_records(subjects, 1, since=started_at)


@pytest.mark.parametrize(
    ("kind", "alias", "status", "message"),
    [
        ("missing", "missing", 404, "Link not found1"),
        ("deleted", "link-alias", 404, "Link not found1"),
        ("expired", "link-alias", 404, "Link not found3"),
        ("null-url", "link-alias", 404, "Link not found3"),
        ("pixel-new", "link-alias", 404, "Link not found2"),
        ("pixel-expired", "link-alias", 404, "Link not found3"),
        ("legacy-case", "LEGACYALIAS", 404, "Link not found1"),
    ],
)
def test_shortened_link_missing_and_expired_variants(subjects, kind, alias, status, message):
    from datetime import datetime

    changes = (
        {"deleted": True}
        if kind == "deleted"
        else {"expiration_time": datetime(2020, 1, 1)}
        if kind == "expired"
        else {"long_url": None}
        if kind == "null-url"
        else {"is_tracking_pixel_link": True, "is_trackingpixel_legacy_endpoint": False}
        if kind == "pixel-new"
        else {"is_tracking_pixel_link": True, "expiration_time": datetime(2020, 1, 1)}
        if kind == "pixel-expired"
        else {"alias": "LegacyAlias"}
        if kind == "legacy-case"
        else {}
    )
    seed_link(subjects, **changes)
    send(subjects, "GET", f"/{alias}", status, expected={"message": message})
    assert all((subjects[1].visits.count_documents({}) == subjects[1].tracking_ids.count_documents({}) == 0,))


@pytest.mark.parametrize(
    ("alias", "stored"),
    [("LINK-ALIAS", "link-alias"), ("LegacyAlias", "LegacyAlias"), ("who-protected", "who-protected")],
)
def test_shortened_link_alias_case_and_legacy_names(subjects, alias, stored):
    started_at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    seed_link(subjects, alias=stored)
    existing_tracking(subjects)
    send(subjects, "GET", f"/{alias}", 302, expected_cookie=COOKIE_HEADER)
    assert visit_records(subjects, 1, since=started_at)[0]["alias"] == stored


@pytest.mark.parametrize(
    ("host", "domain", "status"),
    [
        ("localhost:9999", "", 302),
        ("go.rutgers.edu", "", 302),
        ("shrunk.rutgers.edu", "", 302),
        ("custom.example.test", "custom", 302),
        ("wrong.example.test", "custom", 404),
        ("custom.example.test", "other", 404),
        ("127.0.0.1", "", 404),
    ],
)
def test_shortened_link_custom_domain_host(subjects, host, domain, status):
    started_at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    seed_link(subjects, domain=domain)
    existing_tracking(subjects)
    replies = send(
        subjects,
        "GET",
        "/link-alias",
        status,
        expected_cookie=COOKIE_HEADER if status == 302 else None,
        headers={"Host": host},
    )
    if status == 302:
        assert all(reply.headers["location"] == "https://example.com/path" for reply in replies)
        visit_records(subjects, 1, since=started_at)
    else:
        assert replies[0].json() == {"message": "Domain not found"}
        assert all((subjects[1].visits.count_documents({}) == 0,))
    assert all((subjects[1].tracking_ids.count_documents({}) == 0,))


def test_shortened_link_legacy_pixel_redirect_has_no_tracking_side_effect(subjects):
    seed_link(subjects, is_tracking_pixel_link=True)
    replies = send(subjects, "GET", "/link-alias", 302)
    assert all(reply.headers["location"] == "/api/core/t/link-alias" for reply in replies)
    assert all((subjects[1].visits.count_documents({}) == subjects[1].tracking_ids.count_documents({}) == 0,))


def test_shortened_link_allocates_cookie_and_reuses_it(subjects):
    seed_link(subjects)
    client, db = subjects
    reply = client.get("/link-alias", headers={"X-Request-ID": "identity-route-parity"})
    assert reply.status_code == 302
    cookie = reply.cookies["shrunkid"]
    assert len(cookie) == 24
    from bson import ObjectId

    assert ObjectId.is_valid(cookie)
    assert db.tracking_ids.count_documents({}) == 1
    assert db.tracking_ids.find_one({"_id": ObjectId(cookie)}) is not None
    wait_for_visit_count(db, LINK, 1)
    assert db.visits.find_one({"link_id": LINK})["tracking_id"] == cookie
    assert reply.headers["set-cookie"] == f"shrunkid={cookie}; HttpOnly; Max-Age=31536000; Path=/; SameSite=lax"
    assert reply.headers["location"] == "https://example.com/path"
    repeat = client.get("/link-alias")
    assert repeat.cookies["shrunkid"] == cookie
    assert db.tracking_ids.count_documents({}) == 1
    wait_for_visit_count(db, LINK, 2)
    assert db.visits.count_documents({"link_id": LINK, "tracking_id": cookie}) == 2
    assert db.urls.find_one({"_id": LINK})["unique_visits"] == 3
    send(subjects, "OPTIONS", "/link-alias", 200)


def test_shortened_link_invalid_domain_does_not_allocate_tracking_id(subjects):
    seed_link(subjects, domain="custom")
    send(
        subjects,
        "GET",
        "/link-alias",
        404,
        expected={"message": "Domain not found"},
        headers={"Host": "wrong.example.test"},
    )
    assert all((subjects[1].tracking_ids.count_documents({}) == 0,))
    assert all((subjects[1].visits.count_documents({}) == 0,))


def test_shortened_link_head_tracks_and_options_does_not(subjects):
    started_at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    seed_link(subjects)
    existing_tracking(subjects)
    replies = send(subjects, "HEAD", "/link-alias", 302, expected_cookie=COOKIE_HEADER)
    assert all(reply.content == b"" for reply in replies)
    visit_records(subjects, 1, since=started_at)
    send(subjects, "OPTIONS", "/link-alias", 200)
    send(subjects, "POST", "/link-alias", 405)
    assert all((subjects[1].visits.count_documents({}) == 1,))


def test_shortened_link_existing_domains_and_pixels_with_feature_flags_disabled(config_file, tmp_path, request):
    started_at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    from tests.wire import servers

    with servers(
        config_file,
        tmp_path,
        SHRUNK_DOMAINS_ENABLED="0",
        SHRUNK_TRACKING_PIXELS_ENABLED="0",
    ) as pair:
        with isolated(pair) as subjects:
            seed_link(subjects, domain="custom")
            existing_tracking(subjects)
            send(
                subjects,
                "GET",
                "/link-alias",
                302,
                expected_cookie=COOKIE_HEADER,
                headers={"Host": "custom.example.test"},
            )
            visit_records(subjects, 1, since=started_at)
            _client, db = subjects
            db.urls.update_one({"_id": LINK}, {"$set": {"is_tracking_pixel_link": True}})
            replies = send(subjects, "GET", "/link-alias", 302, headers={"Host": "wrong.example.test"})
            assert all(reply.headers["location"] == "/api/core/t/link-alias" for reply in replies)
            assert all((subjects[1].visits.count_documents({}) == 1,))
