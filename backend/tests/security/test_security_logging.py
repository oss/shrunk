"""Safe Browsing failures never log the API key embedded in its request URL."""

import logging

import pytest
import requests

from shrunk.client.security import safe_browsing_lookup


@pytest.mark.parametrize("failure", ["http", "timeout", "connection"])
def test_safe_browsing_failures_do_not_log_key_or_request_url(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, failure: str
) -> None:
    api_key = "private-test-key"
    request_url = f"https://safebrowsing.googleapis.com/v4/threatMatches:find?key={api_key}"

    def post(*_args, **_kwargs):
        if failure == "timeout":
            raise requests.Timeout(request_url)
        if failure == "connection":
            raise requests.ConnectionError(request_url)
        response = requests.Response()
        response.status_code = 403
        response.url = request_url
        return response

    monkeypatch.setattr("shrunk.client.security.requests.post", post)
    logger = logging.getLogger("test.safe_browsing")
    with caplog.at_level(logging.WARNING, logger=logger.name):
        detected, status = safe_browsing_lookup("https://example.test", api_key, logger)

    assert detected is False
    assert status != "ON"
    assert api_key not in caplog.text
    assert request_url not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)
