"""Outlook assets retain file response and path validation behavior."""

from pathlib import Path
import pytest
from tests.wire import isolated
from tests.wire import servers
from tests.sessions.test_identity_routes_http import send


@pytest.fixture(scope="module")
def asset_servers(config_file, tmp_path_factory, request):
    directory = tmp_path_factory.mktemp("outlook-assets")
    assets = directory / "published"
    for env in ("dev", "prod"):
        (assets / env / "nested").mkdir(parents=True)
        (assets / env / "nested/addin.js").write_bytes(b"console.log('" + env.encode() + b"');\n")
        (assets / env / "nested/empty.txt").write_bytes(b"")
        (assets / env / "pixel.png").write_bytes(bytes(range(16)))
    (directory / "outside.js").write_text("must not be exposed")
    (assets / "dev/outside.js").symlink_to(directory / "outside.js")
    with servers(
        config_file,
        directory,
        SHRUNK_OUTLOOK_ASSETS_DIR=str(assets),
    ) as pair:
        yield pair


@pytest.fixture
def asset_subjects(asset_servers):
    with isolated(asset_servers) as pair:
        yield pair


@pytest.mark.parametrize("environment", ["dev", "prod"])
@pytest.mark.parametrize("filename", ["nested/addin.js", "nested/empty.txt", "pixel.png"])
def test_outlook_asset_content_and_methods(asset_subjects, environment, filename):
    path = "/outlook/assets/" + environment + "/" + filename
    replies = send(asset_subjects, "GET", path, 200)
    for response in replies:
        assert response.headers["cache-control"] == "no-cache"
        assert response.headers["etag"]
        assert response.headers["last-modified"]
        assert response.headers["content-disposition"] == "inline; filename=" + filename.rsplit("/", 1)[-1]
    heads = send(asset_subjects, "HEAD", path, 200)
    assert heads[0].content == b""
    assert heads[0].headers["content-length"] == replies[0].headers["content-length"]
    send(asset_subjects, "OPTIONS", path, 200)
    send(asset_subjects, "POST", path, 405)


@pytest.mark.parametrize("environment", ["dev", "prod"])
@pytest.mark.parametrize(
    "condition", ["etag", "modified", "range", "suffix", "unsatisfiable", "if-range", "stale-etag"]
)
def test_outlook_asset_conditionals_and_ranges(asset_subjects, environment, condition):
    path = "/outlook/assets/" + environment + "/nested/addin.js"
    initial = [asset_subjects[0].get(path)]
    (client, _), first = (asset_subjects, initial[0])
    headers = {"X-Request-ID": "outlook-assets-parity"}
    if condition == "etag":
        headers["If-None-Match"] = first.headers["etag"]
    elif condition == "modified":
        headers["If-Modified-Since"] = first.headers["last-modified"]
    elif condition == "stale-etag":
        headers["If-None-Match"] = '"stale"'
    else:
        headers["Range"] = (
            "bytes=-4" if condition == "suffix" else "bytes=999-1000" if condition == "unsatisfiable" else "bytes=0-3"
        )
        if condition == "if-range":
            headers["If-Range"] = first.headers["etag"]
    reply = client.get(path, headers=headers)
    expected = (
        304
        if condition in ("etag", "modified")
        else 416
        if condition == "unsatisfiable"
        else 200
        if condition == "stale-etag"
        else 206
    )
    assert reply.status_code == expected, reply.text
    assert reply.headers["x-request-id"] == "outlook-assets-parity"
    if expected == 304:
        assert reply.content == b""
    if expected == 206:
        assert reply.content == (first.content[-4:] if condition == "suffix" else first.content[:4])


@pytest.mark.parametrize(
    ("path", "status"),
    [
        ("/outlook/assets/invalid/nested/addin.js", 400),
        ("/outlook/assets/DEV/nested/addin.js", 400),
        ("/outlook/assets/dev/missing.js", 404),
        ("/outlook/assets/prod/missing.js", 404),
        ("/outlook/assets/dev/%2e%2e/outside.js", 404),
        ("/outlook/assets/dev/outside.js", 404),
        ("/outlook/assets/dev/", 404),
    ],
)
def test_outlook_asset_missing_and_unsafe_paths(asset_subjects, path, status):
    send(asset_subjects, "GET", path, status)


@pytest.mark.parametrize(
    "path",
    [
        "/static/data/contributors.json",
        "/outlook/assets/dev/nested/addin.js",
        "/outlook/assets/prod/nested/addin.js",
    ],
)
def test_proxy_file_validators_survive_gzip_acceptance(asset_subjects, tmp_path, path):
    import httpx
    from tests.sessions.test_sso_proxy import apache_proxy

    index, (backend, _db) = (0, asset_subjects)
    directory = tmp_path / str(index)
    directory.mkdir()
    with apache_proxy(str(backend.base_url), directory, assets=True) as url:
        with httpx.Client(base_url=url, timeout=15, trust_env=False) as client:
            headers = {"Accept-Encoding": "gzip"}
            assert client.get("/api/core/enabled", headers=headers).headers.get("content-encoding") == "gzip"
            first = client.get(path, headers=headers)
            assert first.status_code == 200
            assert "content-encoding" not in first.headers
            etag = first.headers["etag"]
            revalidated = client.get(path, headers={**headers, "If-None-Match": etag})
            assert revalidated.status_code == 304
            assert revalidated.content == b""
            identity = client.get(path, headers={"Accept-Encoding": "identity"})
            assert identity.headers["etag"] == etag
            assert identity.content == first.content
            ranged = client.get(path, headers={**headers, "Range": "bytes=0-5"})
            assert ranged.status_code == 206
            assert ranged.content == first.content[:6]
            assert "content-encoding" not in ranged.headers
