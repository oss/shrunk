"""Resolve an asset inside its configured directory."""

from pathlib import Path
from werkzeug.security import safe_join


def asset_path(directory: Path, filename: str) -> Path:
    joined = safe_join(str(directory), filename)
    if joined is None:
        raise FileNotFoundError(filename)
    path = Path(joined).resolve()
    if not path.is_relative_to(directory.resolve()) or not path.is_file():
        raise FileNotFoundError(filename)
    return path
