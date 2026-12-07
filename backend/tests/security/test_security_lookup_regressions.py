"""Shared security transport preserves fail-open behavior without logging credentials."""

import logging
import requests
from shrunk.client.security import safe_browsing_lookup


def test_safe_browsing_error_does_not_log_key(monkeypatch, caplog):
    key = "private-test-api-key"
    response = requests.Response()
    response.status_code = 503
    response.url = "https://safebrowsing.googleapis.com/?key=" + key
    monkeypatch.setattr(requests, "post", lambda *args, **kwargs: response)
    with caplog.at_level(logging.WARNING):
        detected, status = safe_browsing_lookup("https://example.com", key, logging.getLogger("shrunk.lookup-test"))
    assert detected is False
    assert "Google Safe Browsing API request failed" in status
    assert key not in caplog.text
