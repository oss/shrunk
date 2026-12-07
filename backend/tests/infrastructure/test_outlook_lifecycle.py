"""Regression tests for Outlook authentication, staging and asset paths."""

from io import BytesIO
import hashlib
import hmac
import json
import logging
from pathlib import Path
import stat
from unittest.mock import Mock
from zipfile import ZipFile, ZipInfo
import pytest
import requests
from shrunk.settings import Settings
from shrunk.util.github import published_assets

LOGGER = logging.getLogger("shrunk-outlook-tests")


def settings_for_assets(root):
    return Settings.model_construct(outlook_assets_dir=root)


def test_download_failure_keeps_existing_assets(tmp_path, monkeypatch):
    root = tmp_path / "outlook"
    (root / "dev").mkdir(parents=True)
    asset = root / "dev/old.js"
    asset.write_text("working asset")
    failure = Mock(side_effect=OSError("controlled download failure"))
    monkeypatch.setattr(requests, "get", failure)
    from shrunk.util.github import pull_outlook_assets_from_github

    settings = settings_for_assets(root)
    with pytest.raises(OSError, match="controlled"):
        pull_outlook_assets_from_github(settings, logger=LOGGER)
    assert asset.exists()


def zipped(name="nested/addin.js", content="new", *, symlink=False):
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        member = ZipInfo(name)
        if symlink:
            member.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(member, content)
    return output.getvalue()


def response(url, *, payload=None, content=b"", status=200):
    result = requests.Response()
    result.url = url
    result.status_code = status
    result._content = json.dumps(payload).encode() if payload is not None else content
    return result


@pytest.mark.parametrize(
    "failure", [None, "release", "assets", "dev", "prod", "archive", "traversal", "symlink", "publish"]
)
def test_outlook_release_stages_before_publication(tmp_path, monkeypatch, failure):
    from shrunk.util.github import pull_outlook_assets_from_github

    root = tmp_path / "outlook"
    for env in ("dev", "prod"):
        (root / env / "nested").mkdir(parents=True)
        (root / env / "nested/old.js").write_text("working " + env)
    before = {
        str(path.relative_to(root)): path.read_bytes()
        for env in ("dev", "prod")
        for path in (root / env).rglob("*")
        if path.is_file()
    }
    settings = settings_for_assets(root)
    calls = []

    def get(url, **_kwargs):
        calls.append(url)
        if url.endswith("/latest"):
            return response(
                url,
                payload={"tag_name": "v1", "assets_url": "https://test/assets"},
                status=503 if failure == "release" else 200,
            )
        if url.endswith("/assets"):
            return response(
                url,
                payload=[
                    {"name": env + ".zip", "browser_download_url": "https://test/" + env} for env in ("dev", "prod")
                ],
                status=503 if failure == "assets" else 200,
            )
        env = url.rsplit("/", 1)[-1]
        content = (
            b"bad archive"
            if failure == "archive"
            else zipped(
                "../escaped" if failure == "traversal" else "nested/addin.js",
                "new " + env,
                symlink=failure == "symlink",
            )
        )
        return response(url, content=content, status=503 if failure == env else 200)

    monkeypatch.setattr(requests, "get", get)
    if failure == "publish":
        rename = Path.rename

        def fail_publish(path, target):
            if path.name == "assets":
                raise OSError("controlled publication failure")
            return rename(path, target)

        monkeypatch.setattr(Path, "rename", fail_publish)
    if failure:
        with pytest.raises((OSError, ValueError, requests.HTTPError, __import__("zipfile").BadZipFile)):
            pull_outlook_assets_from_github(settings, logger=LOGGER)
        assert {
            str(path.relative_to(root)): path.read_bytes()
            for env in ("dev", "prod")
            for path in (root / env).rglob("*")
            if path.is_file()
        } == before
    else:
        pull_outlook_assets_from_github(settings, logger=LOGGER)
        assert len(calls) == 4
        assert {
            str(path.relative_to(published_assets(root))): path.read_bytes()
            for path in published_assets(root).rglob("*")
            if path.is_file()
        } == {env + "/nested/addin.js": ("new " + env).encode() for env in ("dev", "prod")}
    assert not (tmp_path / "escaped").exists()
    assert not list(tmp_path.glob(".outlook-staging-*"))


def test_webhook_without_configured_secret_is_not_public():
    module = __import__("shrunk.util.verification", fromlist=["verify_signature"])
    body = b'{"ref_type":"tag"}'
    signature = "sha256=" + hmac.new(b"", body, hashlib.sha256).hexdigest()
    with pytest.raises(ValueError, match="not configured"):
        module.verify_signature(body, "", signature, logger=LOGGER)
