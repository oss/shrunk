"""Download a complete Outlook release before replacing the published assets."""

from io import BytesIO
from contextlib import contextmanager
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
import fcntl
import logging
import shutil
import stat
import tempfile
from zipfile import ZipFile
from uuid import uuid4
import requests
from shrunk.settings import Settings

RELEASE_URL = "https://api.github.com/repos/oss/Shrunk-Outlook-Add-In/releases/latest"
HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}


def extract_assets(content: bytes, destination: Path) -> None:
    with ZipFile(BytesIO(content)) as archive:
        for member in archive.infolist():
            path = PurePosixPath(member.filename)
            if (
                path.is_absolute()
                or ".." in path.parts
                or "\\" in member.filename
                or stat.S_ISLNK(member.external_attr >> 16)
            ):
                raise ValueError("Unsafe Outlook archive member")
        archive.extractall(destination)


def published_assets(root: Path) -> Path:
    current = root / "current"
    return current.resolve() if current.is_symlink() else root


@contextmanager
def asset_publication_lock(root: Path, *, shared: bool = False) -> Iterator[None]:
    # Readers hold this only through file open; downloads use a separate lock.
    with (root / ".publication.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
        yield


def pull_outlook_assets_from_github(settings: Settings, *, logger: logging.Logger) -> None:
    root = settings.outlook_assets_dir
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".update.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with tempfile.TemporaryDirectory(prefix=".outlook-staging-", dir=root) as work:
            workspace = Path(work)
            staged = workspace / "assets"
            for environment in ("dev", "prod"):
                (staged / environment).mkdir(parents=True)
            release = requests.get(RELEASE_URL, headers=HEADERS, timeout=30)
            release.raise_for_status()
            assets = requests.get(release.json()["assets_url"], headers=HEADERS, timeout=30)
            assets.raise_for_status()
            environments = set()
            for asset in assets.json():
                environment = "dev" if "dev" in asset["name"] else "prod"
                downloaded = requests.get(asset["browser_download_url"], allow_redirects=True, timeout=60)
                downloaded.raise_for_status()
                extract_assets(downloaded.content, staged / environment)
                environments.add(environment)
            if environments != {"dev", "prod"} or any(not any((staged / env).iterdir()) for env in environments):
                raise ValueError("Outlook release must contain development and production assets")
            releases = root / ".releases"
            releases.mkdir(exist_ok=True)
            generation = releases / uuid4().hex
            staged.rename(generation)
            try:
                with asset_publication_lock(root):
                    previous = published_assets(root)
                    pointer = workspace / "current"
                    pointer.symlink_to(generation.relative_to(root), target_is_directory=True)
                    pointer.replace(root / "current")
            except BaseException:
                shutil.rmtree(generation)
                raise
            with asset_publication_lock(root):
                for old in releases.iterdir():
                    if old not in {generation, previous} and old.is_dir():
                        shutil.rmtree(old)
            logger.info("Updated Outlook assets", extra={"release": release.json().get("tag_name", "")})


if __name__ == "__main__":
    from shrunk.settings import load_settings

    pull_outlook_assets_from_github(load_settings(), logger=logging.getLogger("shrunk"))
