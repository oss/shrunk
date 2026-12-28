"""Tracking-pixel bytes, caching and side effects compared over HTTP."""

from datetime import datetime, timezone
from email.utils import formatdate
from pathlib import Path
from zlib import adler32
from bson import ObjectId
import pytest
from tests.wire import BACKEND
from tests.helpers import wait_for_visit_count
from tests.wire import isolated
from tests.wire import servers
from tests.sessions.test_identity_routes_http import send, authenticate
from tests.links.test_link_routes import link_servers, seed_link, LINK  # noqa: F401
from tests.links.test_redirect_routes import existing_tracking, COOKIE_HEADER, COOKIE, visit_records


@pytest.fixture
def subjects(link_servers):
    with isolated(link_servers) as pair:
        yield pair


def seed_pixel(subjects, alias="pixel.png", **changes):
    seed_link(subjects, alias=alias, is_tracking_pixel_link=True, **changes)


def pixel_metadata(replies, extension, status=200, body=None):
    for reply in replies:
        path = f"{BACKEND / 'shrunk'}/./static/img/pixel.{extension}"
        stat = Path(path).stat()
        # Immutable archives have different paths/mtimes; validate each exact file-derived validator.
        assert reply.headers["etag"] == f'"{stat.st_mtime}-{stat.st_size}-{adler32(path.encode()) & 0xFFFFFFFF}"'
        assert reply.headers["x-image-name"] == f"pixel.{extension}"
        assert reply.headers["cache-control"] == "no-store, no-cache, must-revalidate"
        assert reply.headers["pragma"] == "no-cache"
        assert reply.headers["expires"] == "0"
        assert reply.headers["content-disposition"] == f"inline; filename=pixel.{extension}"
        if status == 304:
            assert reply.content == b""
            assert "content-type" not in reply.headers
            assert "content-length" not in reply.headers
        else:
            assert reply.headers["last-modified"] == formatdate(stat.st_mtime, usegmt=True)
            assert reply.headers["content-type"] == f"image/{extension}"
            if reply.request.method == "HEAD":
                assert reply.content == b""
                assert reply.headers["content-length"] == str(stat.st_size)
            else:
                expected = Path(path).read_bytes() if body is None else body
                assert reply.content == expected
                assert reply.headers["content-length"] == str(len(expected))


@pytest.mark.parametrize("actor", [None, "user", "facstaff", "power", "guest", "admin", "blacklisted"])
def test_pixel_permissions_bytes_and_tracking(subjects, actor):
    started_at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    seed_pixel(subjects)
    authenticate(subjects, actor)
    existing_tracking(subjects)
    replies = send(subjects, "GET", "/api/core/t/pixel.png", 200, expected_cookie=COOKIE_HEADER)
    pixel_metadata(replies, "png")
    assert visit_records(subjects, 1, since=started_at)[0]["alias"] == "pixel.png"


@pytest.mark.parametrize(
    ("alias", "requested", "extension"),
    [
        ("pixel.gif", "pixel.gif", "gif"),
        ("pixel.png", "PIXEL.PNG", "png"),
        ("pixel.gif", "PIXEL.GIF", "gif"),
        ("pixel", "pixel", "gif"),
        ("Legacy.PNG", "Legacy.PNG", "png"),
    ],
)
def test_pixel_extensions_case_fallback_and_legacy_aliases(subjects, alias, requested, extension):
    started_at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    seed_pixel(subjects, alias)
    existing_tracking(subjects)
    replies = send(subjects, "GET", f"/api/core/t/{requested}", 200, expected_cookie=COOKIE_HEADER)
    pixel_metadata(replies, extension)
    assert visit_records(subjects, 1, since=started_at)[0]["alias"] == alias


@pytest.mark.parametrize(
    ("kind", "path", "status", "text"),
    [
        ("missing", "missing.png", 404, "There was an error trying to find your tracking pixel."),
        ("deleted", "pixel.png", 404, "There was an error trying to find your tracking pixel."),
        ("expired", "pixel.png", 404, "There was an error trying to find your tracking pixel."),
        ("ordinary", "pixel.png", 404, "There was an error trying to find your tracking pixel."),
        ("invalid-ext", "pixel.jpg", 400, "Bad Request. Invalid file extension."),
        ("invalid-ext", "pixel.exe", 400, "Bad Request. Invalid file extension."),
    ],
)
def test_pixel_errors_have_no_tracking_writes(subjects, kind, path, status, text):
    if kind == "ordinary":
        seed_link(subjects, alias="pixel.png")
    else:
        seed_pixel(
            subjects,
            deleted=kind == "deleted",
            **({"expiration_time": datetime(2020, 1, 1)} if kind == "expired" else {}),
        )
    replies = send(subjects, "GET", f"/api/core/t/{path}", status)
    assert all(reply.text == text for reply in replies)
    assert all((subjects[1].visits.count_documents({}) == subjects[1].tracking_ids.count_documents({}) == 0,))


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("?mid=mail&uid=user&source=qr", {"mid": "mail", "uid": "user"}),
        ("?mid=first&mid=last&uid=first&uid=last", {"mid": "first", "uid": "first"}),
        ("?mid=&uid=", {}),
    ],
)
def test_pixel_tracking_query_fields(subjects, query, expected):
    started_at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    seed_pixel(subjects)
    existing_tracking(subjects)
    replies = send(subjects, "GET", "/api/core/t/pixel.png" + query, 200, expected_cookie=COOKIE_HEADER)
    pixel_metadata(replies, "png")
    row = visit_records(subjects, 1, since=started_at)[0]
    assert {key: row[key] for key in ("mid", "uid", "source") if key in row} == expected


def per_server_pixel(subjects, header_sets, status, *, body=None):
    replies = [
        subjects[0].get("/api/core/t/pixel.png", headers={"X-Request-ID": "identity-route-parity", **header_sets[0]})
    ]
    assert all(reply.status_code == status for reply in replies)
    assert all(reply.headers["x-request-id"] == "identity-route-parity" for reply in replies)
    assert all(reply.headers["set-cookie"] == COOKIE_HEADER for reply in replies)
    pixel_metadata(replies, "png", status, body)
    return replies


@pytest.mark.parametrize(
    "kind", ["etag", "wildcard", "modified-since", "nonmatch", "range", "if-range", "bad-if-range"]
)
def test_pixel_conditional_and_range_delivery(subjects, kind):
    started_at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    seed_pixel(subjects)
    existing_tracking(subjects)
    first = send(subjects, "GET", "/api/core/t/pixel.png", 200, expected_cookie=COOKIE_HEADER)
    pixel_metadata(first, "png")
    if kind == "etag":
        headers, status = [{"If-None-Match": reply.headers["etag"]} for reply in first], 304
    elif kind == "wildcard":
        headers, status = [{"If-None-Match": "*"} for _ in first], 304
    elif kind == "modified-since":
        headers, status = [{"If-Modified-Since": reply.headers["last-modified"]} for reply in first], 304
    elif kind == "nonmatch":
        headers, status = [{"If-None-Match": '"not-matching"'} for _ in first], 200
    elif kind == "range":
        headers, status = [{"Range": "bytes=0-0"} for _ in first], 206
    elif kind == "if-range":
        headers, status = [{"Range": "bytes=0-0", "If-Range": reply.headers["etag"]} for reply in first], 206
    else:
        headers, status = [{"Range": "bytes=0-0", "If-Range": '"not-matching"'} for _ in first], 200
    replies = per_server_pixel(subjects, headers, status, body=first[0].content[:1] if status == 206 else None)
    if status == 206:
        assert all(reply.headers["content-range"] == "bytes 0-0/70" for reply in replies)
    visit_records(subjects, 2, since=started_at)
    send(subjects, "OPTIONS", "/api/core/t/pixel.png", 200)


def test_pixel_unsatisfiable_range_error_still_records_visit(subjects):
    started_at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    seed_pixel(subjects)
    existing_tracking(subjects)
    replies = send(subjects, "GET", "/api/core/t/pixel.png", 416, headers={"Range": "bytes=1000-"})
    assert all(reply.headers["content-range"] == "bytes */70" for reply in replies)
    visit_records(subjects, 1, since=started_at)


def test_pixel_head_tracks_options_and_wrong_methods_do_not(subjects):
    started_at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    seed_pixel(subjects)
    existing_tracking(subjects)
    replies = send(subjects, "HEAD", "/api/core/t/pixel.png", 200, expected_cookie=COOKIE_HEADER)
    pixel_metadata(replies, "png")
    visit_records(subjects, 1, since=started_at)
    send(subjects, "OPTIONS", "/api/core/t/pixel.png", 200)
    send(subjects, "POST", "/api/core/t/pixel.png", 405)
    assert all((subjects[1].visits.count_documents({}) == 1,))


def test_pixel_generated_cookie_allocation_and_reuse(subjects):
    seed_pixel(subjects)
    replies = []
    client, db = subjects
    reply = client.get("/api/core/t/pixel.png", headers={"X-Request-ID": "identity-route-parity"})
    assert reply.status_code == 200
    cookie = reply.cookies["shrunkid"]
    assert ObjectId.is_valid(cookie)
    assert db.tracking_ids.count_documents({}) == 1
    assert db.tracking_ids.find_one({"_id": ObjectId(cookie)}) is not None
    wait_for_visit_count(db, LINK, 1)
    assert db.visits.find_one({"link_id": LINK})["tracking_id"] == cookie
    assert reply.headers["set-cookie"] == f"shrunkid={cookie}; HttpOnly; Max-Age=31536000; Path=/; SameSite=lax"
    repeat = client.get("/api/core/t/pixel.png")
    assert repeat.cookies["shrunkid"] == cookie
    assert db.tracking_ids.count_documents({}) == 1
    wait_for_visit_count(db, LINK, 2)
    assert db.visits.count_documents({"link_id": LINK, "tracking_id": cookie}) == 2
    assert db.urls.find_one({"_id": LINK})["unique_visits"] == 3
    replies.append(reply)
    pixel_metadata(replies, "png")
    send(subjects, "OPTIONS", "/api/core/t/pixel.png", 200)


def test_pixel_existing_delivery_ignores_creation_feature_flag(config_file, tmp_path, request):
    started_at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    with servers(
        config_file,
        tmp_path,
        SHRUNK_TRACKING_PIXELS_ENABLED="0",
    ) as pair:
        with isolated(pair) as subjects:
            seed_pixel(subjects)
            existing_tracking(subjects)
            replies = send(subjects, "GET", "/api/core/t/pixel.png", 200, expected_cookie=COOKIE_HEADER)
            pixel_metadata(replies, "png")
            visit_records(subjects, 1, since=started_at)


def test_pixel_legacy_shortened_route_follows_to_delivery(subjects):
    started_at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    seed_pixel(subjects)
    existing_tracking(subjects)
    first = send(subjects, "GET", "/pixel.png", 302)
    assert all(reply.headers["location"] == "/api/core/t/pixel.png" for reply in first)
    replies = send(subjects, "GET", first[0].headers["location"], 200, expected_cookie=COOKIE_HEADER)
    pixel_metadata(replies, "png")
    visit_records(subjects, 1, since=started_at)
