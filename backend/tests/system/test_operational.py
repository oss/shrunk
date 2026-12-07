"""Frozen HTTP expectations checked against the FastAPI server."""

import hashlib
import json
from pathlib import Path

import pytest

FIXTURES = json.loads((Path(__file__).resolve().parents[1] / "fixtures/public_contract.json").read_text())


@pytest.mark.parametrize("case", FIXTURES["cases"], ids=lambda case: f"{case['method']} {case['path']}")
def test_operational_contract(http_client, test_config, case):
    response = http_client.request(case["method"], case["path"], headers={"X-Request-ID": "http-regression"})
    assert response.status_code == case["status"]
    assert response.headers["content-type"] == case["content_type"]
    assert response.headers["x-request-id"] == "http-regression"
    assert sorted(response.headers.get("allow", "").split(", ")) == case["allow"]
    if case["method"] == "HEAD":
        assert response.content == b""
        if case["path"] in {"/api/core/enabled", "/api/core/motd"}:
            get = http_client.get(case["path"])
            assert response.headers["content-length"] == str(len(get.content))
        else:
            assert response.headers["content-length"] == case["content_length"]
    elif case["method"] == "GET" and case["path"] == "/api/core/enabled":
        # Explicit profile values; no framework import or response normalization.
        aliases = {
            "devLogins": "SHRUNK_DEV_LOGINS",
            "trackingPixel": "SHRUNK_TRACKING_PIXELS_ENABLED",
            "domains": "SHRUNK_DOMAINS_ENABLED",
            "googleSafeBrowsing": "SHRUNK_GOOGLE_SAFEBROWSE_ENABLED",
        }
        assert response.json() == {
            key: test_config.get(alias, "0").lower() in {"1", "true"} for key, alias in aliases.items()
        }
    elif case["method"] == "GET" and case["path"] == "/api/core/motd":
        assert response.text == test_config["SHRUNK_MOTD"]
    elif "json_sha256" in case:
        digest = hashlib.sha256(json.dumps(response.json(), sort_keys=True).encode()).hexdigest()
        assert digest == case["json_sha256"]
    elif "json" in case:
        assert response.json() == case["json"]
    else:
        assert response.text == case["body"]


def test_help_desk_is_removed_without_deleting_records(http_client, database):
    identifier = database.tickets.insert_one({"reporter": "former-user", "status": "open"}).inserted_id
    assert "helpDesk" not in http_client.get("/api/core/enabled").json()
    for method, path in [
        ("GET", "/api/core/ticket"),
        ("POST", "/api/core/ticket"),
        ("GET", "/api/core/ticket/text"),
        ("POST", "/api/core/ticket/email"),
        ("PATCH", f"/api/core/ticket/{identifier}"),
        ("DELETE", f"/api/core/ticket/{identifier}"),
        ("GET", "/static/html/tickets/confirmation.html"),
    ]:
        assert http_client.request(method, path).status_code == 404
    assert database.tickets.find_one({"_id": identifier})["status"] == "open"
    database.tickets.delete_one({"_id": identifier})
