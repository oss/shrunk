"""Publication on a stable root, including the container build's real tmpfs mount."""

from concurrent.futures import ProcessPoolExecutor
from concurrent.futures import ThreadPoolExecutor
import asyncio
from threading import Event
from io import BytesIO
import json
import logging
import multiprocessing
import os
from pathlib import Path
import shutil
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

import pytest
import requests

from shrunk.util.github import published_assets, pull_outlook_assets_from_github
from shrunk.util import file_responses


def release_response(url, version):
    response = requests.Response()
    response.status_code = 200
    response.url = url
    if url.endswith("/latest"):
        body = {"tag_name": version, "assets_url": "https://test/assets"}
        response._content = json.dumps(body).encode()
    elif url.endswith("/assets"):
        response._content = json.dumps(
            [{"name": env + ".zip", "browser_download_url": "https://test/" + env} for env in ("dev", "prod")]
        ).encode()
    else:
        content = BytesIO()
        with ZipFile(content, "w") as archive:
            archive.writestr("nested/addin.js", version)
        response._content = content.getvalue()
    return response


def publish(root, version):
    with patch("requests.get", side_effect=lambda url, **_kwargs: release_response(url, version)):
        pull_outlook_assets_from_github(
            SimpleNamespace(outlook_assets_dir=Path(root)), logger=logging.getLogger("outlook-publication-test")
        )


@pytest.fixture
def assets_root(request, tmp_path):
    mounted = request.config.getoption("--outlook-mounted-root")
    root = Path(mounted) if mounted else tmp_path / "assets"
    root.mkdir(exist_ok=True)
    if mounted:
        assert root.is_mount(), "The container regression requires a real mounted assets root"
        assert os.access(root.parent, os.W_OK)
    assert not list(root.iterdir()), "Use an empty disposable asset directory"
    yield root
    for child in root.iterdir():
        if child.is_symlink() or child.is_file():
            child.unlink()
        else:
            shutil.rmtree(child)


def test_publication_keeps_mount_and_old_readers(assets_root):
    root = assets_root
    inode = root.stat().st_dev, root.stat().st_ino
    for env in ("dev", "prod"):
        (root / env).mkdir()
        (root / env / "legacy.js").write_text("legacy")
    publish(root, "first")
    first = published_assets(root)
    assert first != root
    assert (first / "prod/nested/addin.js").read_text() == "first"
    with (first / "prod/nested/addin.js").open("rb") as reader:
        with ProcessPoolExecutor(max_workers=4, mp_context=multiprocessing.get_context("spawn")) as pool:
            list(pool.map(publish, [str(root)] * 8, [str(i) for i in range(8)]))
        assert reader.read() == b"first"
    current = published_assets(root)
    assert (current / "dev/nested/addin.js").read_text() == (current / "prod/nested/addin.js").read_text()
    assert not first.exists()
    assert len(list((root / ".releases").iterdir())) == 2
    assert (root / "prod/legacy.js").read_text() == "legacy"
    assert (root.stat().st_dev, root.stat().st_ino) == inode
    assert not list(root.glob(".outlook-staging-*"))


def test_failed_pointer_switch_keeps_previous_release(assets_root, monkeypatch):
    root = assets_root
    publish(root, "first")
    previous = published_assets(root)
    releases = set((root / ".releases").iterdir())
    replace = Path.replace

    def fail_pointer(path, target):
        if Path(target) == root / "current":
            raise OSError("controlled pointer publication failure")
        return replace(path, target)

    monkeypatch.setattr(Path, "replace", fail_pointer)
    with pytest.raises(OSError, match="publication failure"):
        publish(root, "second")
    assert published_assets(root) == previous
    assert (previous / "prod/nested/addin.js").read_text() == "first"
    assert set((root / ".releases").iterdir()) == releases


def test_repeated_release_prunes_and_keeps_open_response(assets_root):
    publish(assets_root, "same-release")
    original = published_assets(assets_root)
    response = file_responses.outlook_asset_response(assets_root, "prod", "nested/addin.js", {"REQUEST_METHOD": "GET"})
    for _ in range(5):
        publish(assets_root, "same-release")
    assert not original.exists()
    assert len(list((assets_root / ".releases").iterdir())) == 2

    async def read_stream():
        try:
            return b"".join([chunk async for chunk in response.body_iterator])
        finally:
            response._close()

    assert asyncio.run(read_stream()) == b"same-release"


def test_publication_waits_for_resolved_asset_to_open(assets_root, monkeypatch):
    publish(assets_root, "first")
    resolved = Event()
    open_file = Event()
    downloading = Event()
    resolve = file_responses.published_assets

    def delayed_resolve(root):
        path = resolve(root)
        resolved.set()
        assert open_file.wait(5)
        return path

    monkeypatch.setattr(file_responses, "published_assets", delayed_resolve)

    def download(url, **_kwargs):
        downloading.set()
        return release_response(url, "second")

    with ThreadPoolExecutor(max_workers=2) as pool:
        reading = pool.submit(
            file_responses.outlook_asset_response,
            assets_root,
            "prod",
            "nested/addin.js",
            {"REQUEST_METHOD": "GET"},
        )
        assert resolved.wait(5)
        with patch("requests.get", side_effect=download):
            publishing = pool.submit(
                pull_outlook_assets_from_github,
                SimpleNamespace(outlook_assets_dir=assets_root),
                logger=logging.getLogger("outlook-publication-test"),
            )
            try:
                assert downloading.wait(5)
                assert not publishing.done()
            finally:
                open_file.set()
            response = reading.result(timeout=5)
            publishing.result(timeout=5)
        response._close()
    assert (published_assets(assets_root) / "prod/nested/addin.js").read_text() == "second"
