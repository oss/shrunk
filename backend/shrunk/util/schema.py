"""Shared request formats, including the ISO forms accepted by existing parsers."""

from datetime import datetime
from jsonschema import FormatChecker

REQUEST_FORMAT_CHECKER = FormatChecker()


@REQUEST_FORMAT_CHECKER.checks("date-time", raises=(ValueError, TypeError))
def is_iso_datetime(value: object) -> bool:
    if isinstance(value, str):
        datetime.fromisoformat(value.replace("Z", ""))
    return True
