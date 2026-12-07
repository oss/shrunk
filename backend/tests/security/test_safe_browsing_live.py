"""Check Google Safe Browsing when a configured key and live network are available."""

import pytest
import asyncio
import logging
from pymongo import AsyncMongoClient
from shrunk.client.security_async import security_risk_detected, get_security_state


@pytest.mark.parametrize(
    ("url", "detected"),
    [
        ("http://testsafebrowsing.appspot.com/apiv4/ANY_PLATFORM/MALWARE/URL/", True),
        ("https://google.com/", False),
    ],
)
def test_google_safe_browsing_live(db, request: pytest.FixtureRequest, url: str, detected: bool) -> None:
    settings = db.settings
    if request.config.getoption("--offline-integrations"):
        pytest.skip("live integration disabled by --offline-integrations")
    if not settings.google_safebrowse_enabled:
        pytest.skip("Google Safe Browsing is disabled in the configured settings")
    if not settings.google_safebrowse_api_key.get_secret_value():
        pytest.skip("Google Safe Browsing API key not configured")

    async def check():
        async with AsyncMongoClient(**settings.mongo_options()) as connection:
            database = connection[db.db.name]
            assert (
                await security_risk_detected(database, url, settings, logging.getLogger("safe-browsing-live"))
                is detected
            )
            assert (await get_security_state(database, settings))["latest_status"] == "ON"

    asyncio.run(check())
