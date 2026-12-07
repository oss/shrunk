"""Every packaged static asset retains bytes, metadata, range and cache behavior."""

from pathlib import Path
import pytest
from tests.wire import BACKEND, isolated
from tests.wire import servers
from tests.sessions.test_identity_routes_http import send

STATIC = Path(__file__).resolve().parents[2] / "shrunk/static"
# Keep the baseline inventory explicit so deleting a file cannot silently drop its test.
FILES = [
    "data/contributors.json",
    "data/release_notes.json",
    "img/pixel.gif",
    "img/pixel.png",
]


@pytest.fixture(scope="module")
def static_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("static-servers"),
    ) as pair:
        yield pair


@pytest.fixture
def static_subjects(static_servers):
    with isolated(static_servers) as pair:
        yield pair


@pytest.mark.parametrize("filename", FILES)
def test_static_asset_bytes_headers_and_cache(static_subjects, filename):
    path = "/static/" + filename
    replies = send(static_subjects, "GET", path, 200)
    expected = (STATIC / filename).read_bytes()
    assert replies[0].content == expected
    for response in replies:
        assert response.headers["cache-control"] == "no-cache"
        assert response.headers["etag"]
        assert response.headers["last-modified"]
        assert response.headers["content-disposition"] == "inline; filename=" + filename.rsplit("/", 1)[-1]
    heads = send(static_subjects, "HEAD", path, 200)
    assert heads[0].content == b""
    assert heads[0].headers["content-length"] == str(len(expected))
    send(static_subjects, "OPTIONS", path, 200)
    send(static_subjects, "POST", path, 405)
    (client, _), initial = (static_subjects, replies[0])
    # ETags include the absolute archive/source path; validate each server's own validators.
    for header, value in (
        ("If-None-Match", initial.headers["etag"]),
        ("If-Modified-Since", initial.headers["last-modified"]),
    ):
        response = client.get(path, headers={header: value})
        assert response.status_code == 304
        assert response.content == b""
    response = client.get(path, headers={"Range": "bytes=0-3", "If-Range": initial.headers["etag"]})
    assert response.status_code == 206
    assert response.content == expected[:4]
    assert response.headers["content-range"] == f"bytes 0-3/{len(expected)}"
    response = client.get(path, headers={"If-None-Match": '"stale"'})
    assert response.status_code == 200
    assert response.content == expected


@pytest.mark.parametrize(
    "filename", ["missing.json", "data/missing.json", "%2e%2e/settings.py", "data/%2e%2e/%2e%2e/settings.py", ""]
)
def test_static_missing_and_unsafe_paths(static_subjects, filename):
    send(static_subjects, "GET", "/static/" + filename, 404)


@pytest.mark.parametrize("kind", ["suffix", "unsatisfiable", "stale-if-range"])
def test_static_ranges(static_subjects, kind):
    filename = "data/contributors.json"
    path = "/static/" + filename
    expected = (STATIC / filename).read_bytes()
    headers = {
        "Range": "bytes=-4" if kind == "suffix" else "bytes=99999999-" if kind == "unsatisfiable" else "bytes=0-3"
    }
    if kind == "stale-if-range":
        headers["If-Range"] = '"stale"'
    responses = send(
        static_subjects,
        "GET",
        path,
        416 if kind == "unsatisfiable" else 200 if kind == "stale-if-range" else 206,
        headers=headers,
    )
    if kind != "unsatisfiable":
        assert responses[0].content == (expected if kind == "stale-if-range" else expected[-4:])
    response = responses[0]
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["cache-control"] == "no-cache"
    if kind == "unsatisfiable":
        assert response.headers["content-range"] == f"bytes */{len(expected)}"
    elif kind == "suffix":
        assert response.headers["content-range"] == f"bytes {len(expected) - 4}-{len(expected) - 1}/{len(expected)}"
    else:
        assert "content-range" not in response.headers
