"""Signed Outlook callbacks perform one staged update and no unauthenticated I/O."""

import hashlib
import hmac
import shutil
from pathlib import Path
import pytest
from tests.wire import BACKEND, isolated
from tests.wire import servers
from tests.sessions.test_identity_routes_http import send

SECRET = "outlook-e2e-secret"
PATH = "/outlook/update"


@pytest.fixture(scope="module")
def outlook_servers(config_file, tmp_path_factory, request):
    directory = tmp_path_factory.mktemp("outlook-webhook")
    assets = directory / "published"
    with servers(
        config_file,
        directory,
        GITHUB_OUTLOOK_WEBHOOK_UPDATE_SECRET=SECRET,
        SHRUNK_OUTLOOK_ASSETS_DIR=str(assets),
    ) as pair:
        yield pair, assets


@pytest.fixture
def outlook_subjects(outlook_servers):
    pair, assets = outlook_servers
    with isolated(pair):
        control = assets.parent / "github-mode"
        control.unlink(missing_ok=True)
        yield pair, assets
        control.unlink(missing_ok=True)


def reset_assets(assets):
    shutil.rmtree(assets, ignore_errors=True)
    for env in ("dev", "prod"):
        (assets / env / "nested").mkdir(parents=True)
        (assets / env / "nested/old.js").write_text("working " + env)


def snapshot(assets):
    root = (assets / "current").resolve() if (assets / "current").is_symlink() else assets
    return {
        str(path.relative_to(root)): path.read_bytes()
        for env in ("dev", "prod")
        for path in (root / env).rglob("*")
        if path.is_file()
    }


def signature(body, secret=SECRET):
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


@pytest.mark.parametrize(
    "kind",
    [
        "unsigned",
        "bad-signature",
        "push",
        "branch",
        "tag",
        "ping",
        "missing-event",
        "bad-json",
        "array",
        "no-ref-type",
        "bad-ref-type",
        "extra-fields",
        "download-failure",
        "bad-archive",
    ],
)
def test_outlook_webhook_signed_update(outlook_subjects, kind):
    pair, assets = outlook_subjects
    body = (
        b'{"ref_type":"branch"}'
        if kind == "branch"
        else b"{"
        if kind == "bad-json"
        else b"[]"
        if kind == "array"
        else b"{}"
        if kind == "no-ref-type"
        else b'{"ref_type":1}'
        if kind == "bad-ref-type"
        else b'{"ref_type":"tag","ignored":true}'
        if kind == "extra-fields"
        else b'{"ref_type":"tag"}'
    )
    headers = {
        "X-Request-ID": "outlook-webhook-parity",
        "X-Hub-Signature-256": signature(body),
        "X-GitHub-Event": "push" if kind == "push" else "ping" if kind == "ping" else "create",
    }
    if kind == "unsigned":
        headers.pop("X-Hub-Signature-256")
    if kind == "bad-signature":
        headers["X-Hub-Signature-256"] = "sha256=invalid"
    if kind == "missing-event":
        headers.pop("X-GitHub-Event")
    invalid = kind in ("unsigned", "bad-signature", "bad-json", "array", "bad-ref-type")
    update = kind in ("tag", "extra-fields", "download-failure", "bad-archive")
    if kind in ("download-failure", "bad-archive"):
        (assets.parent / "github-mode").write_text(kind)
    client, db = pair
    reset_assets(assets)
    before = snapshot(assets)
    reply = client.post(PATH, content=body, headers=headers)
    failed = kind in ("download-failure", "bad-archive")
    assert reply.status_code == (401 if invalid else 503 if failed else 200), reply.text
    assert reply.content == (b"Unauthorized" if invalid else b"Unable to update Outlook assets" if failed else b"OK")
    assert reply.headers["x-request-id"] == "outlook-webhook-parity"
    assert reply.headers["content-type"] == "text/html; charset=utf-8"
    assert int(reply.headers["content-length"]) == len(reply.content)
    assert "set-cookie" not in reply.headers
    events = list(db.github_events.find({}, {"_id": 0}))
    assert len(events) == (3 if kind in ("download-failure", "bad-archive") else 4 if update else 0)
    assert all(event["on_event_loop"] is False for event in events)
    if update and kind not in ("download-failure", "bad-archive"):
        assert snapshot(assets) == {
            env + "/nested/addin.js": ("new " + env + ".zip").encode() for env in ("dev", "prod")
        }
    else:
        assert snapshot(assets) == before


@pytest.mark.parametrize(
    ("method", "status"), [("GET", 405), ("HEAD", 405), ("OPTIONS", 200), ("PUT", 405), ("DELETE", 405)]
)
def test_outlook_webhook_methods(outlook_subjects, method, status):
    pair, assets = outlook_subjects
    reset_assets(assets)
    before = snapshot(assets)
    send(pair, method, PATH, status)
    assert all((pair[1].github_events.count_documents({}) == 0,))
    assert snapshot(assets) == before


def test_outlook_webhook_unconfigured_secret(config_file, tmp_path, request):
    assets = tmp_path / "published"
    with servers(
        config_file,
        tmp_path,
        GITHUB_OUTLOOK_WEBHOOK_UPDATE_SECRET="",
        SHRUNK_OUTLOOK_ASSETS_DIR=str(assets),
    ) as pair:
        with isolated(pair):
            reset_assets(assets)
            before = snapshot(assets)
            body = b'{"ref_type":"tag"}'
            send(
                pair,
                "POST",
                PATH,
                401,
                content=body,
                headers={"X-Hub-Signature-256": signature(body, ""), "X-GitHub-Event": "create"},
            )
            assert snapshot(assets) == before
            assert all((pair[1].github_events.count_documents({}) == 0,))
