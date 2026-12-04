import threading
import time
import base64
from datetime import datetime, timezone, timedelta, tzinfo
import random
import csv
from typing import Any, Dict, Tuple, Self
from unittest.mock import Mock

from bson import ObjectId
from flask import Flask
import pytest
import requests
from werkzeug.test import Client

from util import dev_login, create_link, setup_guest_user, assert_not_500
from shrunk.client import ShrunkClient


def test_create_link_expiration(client: Client) -> None:
    """
    Test that we can create a link with an expiration time.

    With the implementation of verifying links with Google Safe Browsing API,
    this test would fail due to the fact that the link expired too fast
    because the API needed time to respond. If there were recent changes to
    the link creation pipeline and this test fails, try increasing the link
    expiration time so that links don't expire before they are tested.

    """

    with dev_login(client, "admin"):
        # Create a link that expires 400 ms in the future
        expiration_time = datetime.now(timezone.utc) + timedelta(milliseconds=400)
        resp = client.post(
            "/api/core/link",
            json={
                "long_url": "https://example.com",
                "expiration_time": expiration_time.isoformat(),
            },
        )
        assert resp.json is not None

        assert resp.status_code == 201
        link_id = resp.json["id"]
        alias0 = resp.json["alias"]

        # Check that alias0 redirects correctly
        resp = client.get(f"/{alias0}")
        assert resp.status_code == 302
        assert resp.headers["Location"] == "https://example.com"

        # Sleep 5 seconds
        time.sleep(5)

        # Check that alias0 no longer exists
        resp = client.get(f"/{alias0}")
        assert resp.status_code == 404

        # Unset the link expiration time
        resp = client.patch(
            f"/api/core/link/{link_id}",
            json={
                "expiration_time": None,
            },
        )
        assert resp.status_code == 204

        # Check that alias0 redirects correctly
        resp = client.get(f"/{alias0}")
        assert resp.status_code == 302
        assert resp.headers["Location"] == "https://example.com"


def test_create_link_org(client: Client) -> None:
    """
    Test that we can create a link with an organization as the owner.
    """

    with dev_login(client, "admin"):
        resp = client.post("/api/core/org", json={"name": "testorg10"})
        assert resp.json is not None
        assert resp.status_code == 200
        org_id = resp.json["id"]

        resp = client.post(
            "/api/core/link",
            json={
                "long_url": "https://example.com",
                "org_id": org_id,
            },
        )
        assert resp.json is not None
        assert resp.status_code == 201
        link_id = resp.json["id"]
        alias = resp.json["alias"]

        # Check that the link redirects correctly
        resp = client.get(f"/{alias}")
        assert resp.status_code == 302
        assert resp.headers["Location"] == "https://example.com"

        resp = client.get(f"/api/core/link/{link_id}")
        assert resp.json is not None
        assert resp.status_code == 200
        assert resp.json["owner"]["_id"] == org_id
        assert resp.json["owner"]["type"] == "org"
        assert resp.json["owner"]["org_name"] == "testorg10"


def test_get_link_transfer_permission_for_org_roles(client: Client) -> None:
    with dev_login(client, "admin"):
        resp = client.post("/api/core/org", json={"name": "transfer-permission-org"})
        assert resp.status_code == 200
        assert resp.json is not None
        org_id = resp.json["id"]

        resp = client.put(f"/api/core/org/{org_id}/member/DEV_USER")
        assert resp.status_code == 204

        resp = client.post(
            "/api/core/link",
            json={"long_url": "https://example.com", "org_id": org_id},
        )
        assert resp.status_code == 201
        assert resp.json is not None
        link_id = resp.json["id"]

        resp = client.get(f"/api/core/link/{link_id}")
        assert resp.status_code == 200
        assert resp.json is not None
        assert resp.json["may_transfer"] is True

    with dev_login(client, "user"):
        resp = client.get(f"/api/core/link/{link_id}")
        assert resp.status_code == 200
        assert resp.json is not None
        assert resp.json["may_transfer"] is True

        resp = client.post(
            "/api/core/link/transfer_bulk",
            json={
                "link_ids": [link_id],
                "owner": {"_id": "DEV_FACSTAFF", "type": "netid"},
            },
        )
        assert resp.status_code == 204

    with dev_login(client, "admin"):
        resp = client.get(f"/api/core/link/{link_id}")
        assert resp.status_code == 200
        assert resp.json is not None
        assert resp.json["owner"] == {"_id": "DEV_FACSTAFF", "type": "netid"}


def test_remove_acl_on_transfer_to_org(client: Client) -> None:
    """Test that org is removed from viewers/editors when transferring link ownership from a user to an org."""

    with dev_login(client, "admin"):
        resp = client.post("/api/core/org", json={"name": "mycoolorg"})
        assert resp.json is not None
        assert resp.status_code == 200
        org_id = resp.json["id"]
        resp = client.post(
            "/api/core/link",
            json={
                "title": "title",
                "long_url": "https://example.com",
                "viewers": [
                    {"_id": org_id, "type": "org"},
                    {"_id": "DEV_test_user", "type": "netid"},
                ],
                "editors": [{"_id": org_id, "type": "org"}],
            },
        )
        assert resp.json is not None
        assert resp.status_code == 201
        link_id = resp.json["id"]

        resp = client.patch(f"/api/core/link/{link_id}", json={"owner": {"_id": org_id, "type": "org"}})
        assert resp.status_code == 204
        resp = client.get(f"/api/core/link/{link_id}")
        assert resp.json is not None
        assert len(resp.json["editors"]) == 0
        assert len(resp.json["viewers"]) == 1
        assert resp.json["viewers"][0]["_id"] == "DEV_test_user"


def test_transfer_from_org_to_user(client: Client) -> None:
    with dev_login(client, "admin"):
        resp = client.post("/api/core/org", json={"name": "testorg"})
        assert resp.status_code == 200
        org_id = resp.json["id"]

        resp = client.put(
            f"/api/core/org/{org_id}/member/DEV_USER",
        )
        assert resp.status_code == 204

        resp = client.patch(
            f"/api/core/org/{org_id}/member/DEV_USER",
            json={"role": "admin"},
        )
        assert resp.status_code == 204

        resp = client.post(
            "/api/core/link",
            json={
                "long_url": "https://example.com",
                "org_id": org_id,
            },
        )
        assert resp.json is not None

        assert resp.status_code == 201
        link_id = resp.json["id"]

    with dev_login(client, "user"):
        resp = client.patch(
            f"/api/core/link/{link_id}",
            json={"owner": {"_id": "DEV_USER", "type": "netid"}},
        )
        assert resp.status_code == 204
        resp = client.get(f"/api/core/link/{link_id}")
        assert resp.status_code == 200
        assert resp.json["owner"]["_id"] == "DEV_USER"
        assert resp.json["owner"]["type"] == "netid"


def test_create_link_bad_long_url(client: Client) -> None:
    """Test that we cannot create a link with a banned long url."""

    long_url = "https://example.com"
    long_url_b32 = str(base64.b32encode(bytes(long_url, "utf8")), "utf8")

    with dev_login(client, "admin"):
        resp = client.put(f"/api/core/role/blocked_url/entity/{long_url_b32}", json={})
        assert resp.status_code == 204

    with dev_login(client, "user"):
        resp = client.post(
            "/api/core/link",
            json={
                "title": "title",
                "long_url": long_url,
            },
        )
        assert resp.status_code == 403


@pytest.mark.parametrize("permission", ["user", "power"])
@pytest.mark.parametrize("suffix", ["?x=1", "#section", ":443/path"])
def test_blocked_domain_variants_remain_blocked_when_head_fails(
    client: Client, app: Flask, monkeypatch: pytest.MonkeyPatch, permission: str, suffix: str
) -> None:
    def unavailable(*_args: Any, **_kwargs: Any) -> None:
        raise requests.RequestException("Simulated HEAD failure; no network request was made")

    monkeypatch.setattr("requests.head", unavailable)
    monkeypatch.setattr(getattr(app, "client").security, "security_measures_on", False)
    blocked = "https://blocked.example.test"
    encoded = base64.b32encode(blocked.encode()).decode()
    with dev_login(client, "admin"):
        assert client.put(f"/api/core/role/blocked_url/entity/{encoded}", json={}).status_code == 204
    with dev_login(client, permission):
        # The existing control blocks the domain without these URL components.
        assert create_link(client, "Blocked control", blocked).status_code == 403
        response = create_link(client, "Blocked variant", blocked + suffix)
    assert response.status_code == 403


def test_modify_link_bad_alias(client: Client, app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = getattr(app, "client")
    modify = Mock(wraps=backend.links.modify)
    monkeypatch.setattr(backend.links, "modify", modify)
    # test short alias
    alias = "test"
    with dev_login(client, "user"):
        resp = create_link(client, "title", "https://rutgers.edu")
        assert resp.json is not None
        assert resp.status_code == 201
        link_id = resp.json["id"]
        linkAlias = resp.json["alias"]

        resp = client.patch(
            f"/api/core/link/{link_id}",
            json={
                "alias": alias,
            },
        )

        assert resp.status_code == 400

        # test existing alias

        resp = client.patch(
            f"/api/core/link/{link_id}",
            json={
                "alias": linkAlias,
            },
        )

        assert resp.status_code == 403
        modify.assert_not_called()

    with dev_login(client, "admin"):
        resp = client.patch(f"/api/core/link/{link_id}", json={"alias": linkAlias})
        assert resp.status_code == 400
        assert resp.json is not None
        assert resp.json["error"]["code"] == "ALIAS_TAKEN"
        modify.assert_not_called()


def test_modify_link_bad_long_url(client: Client) -> None:
    long_url = "https://example.com"
    long_url_b32 = str(base64.b32encode(bytes(long_url, "utf8")), "utf8")

    with dev_login(client, "admin"):
        resp = client.put(f"/api/core/role/blocked_url/entity/{long_url_b32}", json={})
        assert resp.status_code == 204

    with dev_login(client, "user"):
        resp = create_link(client, "title", "https://rutgers.edu")
        assert resp.json is not None
        assert resp.status_code == 201
        link_id = resp.json["id"]

    with dev_login(client, "user"):
        resp = client.patch(
            f"/api/core/link/{link_id}",
            json={
                "long_url": long_url,
            },
        )
        assert resp.status_code == 400


@pytest.mark.parametrize(
    ("long_url", "expected"),
    [
        ("google.com", True),
        ("https://google.com", True),
        ("example.com", False),
        ("https://example.com", False),
        ("https://example.com/path/to?some=thing", False),
    ],
)
def test_validate_long_url(client: Client, long_url: str, expected: bool) -> None:
    blocked_long_url = "https://example.com"
    blocked_long_url_b32 = str(base64.b32encode(bytes(blocked_long_url, "utf8")), "utf8")

    with dev_login(client, "admin"):
        resp = client.put(f"/api/core/role/blocked_url/entity/{blocked_long_url_b32}", json={})
        assert resp.status_code == 204

    long_url_b32 = str(base64.b32encode(bytes(long_url, "utf8")), "utf8")
    with dev_login(client, "user"):
        resp = client.get(f"/api/core/link/validate_long_url/{long_url_b32}")
        assert resp.json is not None
        assert resp.status_code == 200
        assert resp.json["valid"] is expected


@pytest.mark.parametrize(
    ("alias", "expected"),
    [
        ("link", False),  # Endpoint name
        ("abcdef123", True),  # Should be valid
    ],
)
def test_validate_alias(client: Client, alias: str, expected: bool) -> None:
    alias_b32 = str(base64.b32encode(bytes(alias, "utf8")), "utf8")
    with dev_login(client, "user"):
        resp = client.get(f"/api/core/link/validate_reserved_alias/{alias_b32}")
        assert resp.json is not None
        assert resp.status_code == 200
        assert resp.json["valid"] is expected


@pytest.mark.parametrize(
    ("alias", "expected"),
    [
        (10, False),  # Wrong type
        ("aaa", False),  # Too short
        ("!!!!!!!!", False),  # Bad characters
        ("!!!!32i5u!", False),  # Bad characters
        ("asu3h@4th", False),  # Bad characters
        ("asu3&*(%#@4", False),  # Bad characters
        ("link", False),  # Endpoint name
        ("abcdef123", True),
        ("abc.def123", True),
        ("abc-d123", True),
        ("ab___23", True),
        ("10asodiuhadoias", True),
    ],
)
def test_create_bad_alias(client: Client, alias: str, expected: bool) -> None:
    with dev_login(client, "power"):
        resp = client.post(
            "/api/core/link",
            json={
                "title": "title",
                "long_url": "https://example.com",
                "alias": alias,
            },
        )

        if expected:
            assert resp.status_code == 201
        else:
            assert resp.status_code == 400


def test_create_alias_no_power_user(client: Client) -> None:
    with dev_login(client, "user"):
        resp = client.post(
            "/api/core/link",
            json={
                "title": "title",
                "long_url": "https://example.com",
                "alias": "hitestest",
            },
        )

        assert resp.status_code == 403


def test_link_not_owner(client: Client) -> None:
    """Test that a link cannot be manipulated by a non-owner."""

    # Create a link as DEV_ADMIN
    with dev_login(client, "admin"):
        # Create a link and get its ID
        resp = create_link(client, "title", "example.com")
        assert resp.json is not None
        assert 200 <= resp.status_code < 300
        link_id = resp.json["id"]

    # Log in DEV_USER and check that we cannot view/edit the link or its alias
    with dev_login(client, "user"):
        # Check that we cannot get link info
        resp = client.get(f"/api/core/link/{link_id}")
        assert resp.status_code == 403

        # Check that we cannot get link visits
        resp = client.get(f"/api/core/link/{link_id}/visits")
        assert resp.status_code == 403

        # Check that we cannot get link overall stats
        resp = client.get(f"/api/core/link/{link_id}/stats")
        assert resp.status_code == 403

        # Check that we cannot get link visit stats
        resp = client.get(f"/api/core/link/{link_id}/stats/visits")
        assert resp.status_code == 403

        # Check that we cannot get link GeoIP stats
        resp = client.get(f"/api/core/link/{link_id}/stats/geoip")
        assert resp.status_code == 403

        # Check that we cannot get link browser stats
        resp = client.get(f"/api/core/link/{link_id}/stats/browser")
        assert resp.status_code == 403

        # Check that we cannot clear visits
        resp = client.post(f"/api/core/link/{link_id}/clear_visits")
        assert resp.status_code == 403

        # Check that we cannot delete the link
        resp = client.delete(f"/api/core/link/{link_id}")
        assert resp.status_code == 403


def test_get_link_info_bad_id(client: Client) -> None:
    with dev_login(client, "user"):
        resp = client.get("/api/core/link/not_an_id")
        assert resp.status_code == 404


def test_get_link_nonexistent(client: Client) -> None:
    with dev_login(client, "user"):
        resp = client.get("/api/core/link/5fa30b6801cc0db00872569b")
        assert resp.status_code == 404


def test_modify_link_nonexistent(client: Client) -> None:
    with dev_login(client, "user"):
        resp = client.patch(
            "/api/core/link/5fa30b6801cc0db00872569b",
            json={
                "title": "new title",
            },
        )
        assert resp.status_code == 404


def test_delete_link_nonexistent(client: Client) -> None:
    with dev_login(client, "user"):
        resp = client.delete("/api/core/link/5fa30b6801cc0db00872569b")
        assert resp.status_code == 404


def test_clear_visits_nonexistent(client: Client) -> None:
    with dev_login(client, "user"):
        resp = client.post("/api/core/link/5fa30b6801cc0db00872569b/clear_visits")
        assert resp.status_code == 404


def test_get_deleted(client: Client) -> None:
    with dev_login(client, "user"):
        resp = client.post(
            "/api/core/link",
            json={
                "title": "title",
                "long_url": "https://example.com",
            },
        )
        assert resp.json is not None
        assert resp.status_code == 201
        link_id = resp.json["id"]
        alias0 = resp.json["alias"]

        # Delete the link
        resp = client.delete(f"/api/core/link/{link_id}")
        assert resp.status_code == 204

        # Check that the link info is no longer accessible
        resp = client.get(f"/api/core/link/{link_id}")
        assert resp.status_code == 404

    with dev_login(client, "admin"):
        # Get the link info as admin, check that the alias exists
        resp = client.get(f"/api/core/link/{link_id}")
        assert resp.json is not None
        assert resp.status_code == 200

        info = resp.json
        assert info["alias"] == alias0
        assert info["deleted"] is True


def test_request_and_cancel_edit_access(client: Client) -> None:
    with dev_login(client, "user"):
        resp = create_link(client, "title", "https://example.com")
        assert resp.json is not None
        assert resp.status_code == 201
        link_id = resp.json["id"]

    with dev_login(client, "admin"):
        resp = client.post(f"/api/core/link/{link_id}/request_edit_access")
        assert_not_500(resp)
        assert resp.status_code == 204

        resp = client.post(f"/api/core/link/{link_id}/cancel_request_edit_access")
        assert_not_500(resp)
        assert resp.status_code == 204


def test_request_edit_access_org_owned_link_returns_clean_error(client: Client) -> None:
    """request_edit_access assumes a single netid owner to email; for an
    org-owned link it must return a clean 4xx, not crash."""
    with dev_login(client, "admin"):
        resp = client.post("/api/core/org", json={"name": "edit access org"})
        assert resp.json is not None
        assert resp.status_code == 200
        org_id = resp.json["id"]

        resp = client.post(
            "/api/core/link",
            json={"title": "org link", "long_url": "https://example.com", "org_id": org_id},
        )
        assert resp.json is not None
        assert resp.status_code == 201
        link_id = resp.json["id"]

        resp = client.post(f"/api/core/link/{link_id}/request_edit_access")
        assert_not_500(resp)
        assert resp.status_code == 400


def test_pending_edit_access_requests_are_visible_to_owner(client: Client) -> None:
    with dev_login(client, "user"):
        resp = create_link(client, "title", "https://example.com")
        assert resp.json is not None
        assert resp.status_code == 201
        link_id = resp.json["id"]

    with dev_login(client, "admin"):
        resp = client.post(f"/api/core/link/{link_id}/request_edit_access")
        assert resp.status_code == 204

    with dev_login(client, "user"):
        resp = client.get("/api/core/request/pending")
        assert resp.json is not None
        assert resp.status_code == 200
        pending_link_ids = [r["link_id"] for r in resp.json["requests"]]
        assert link_id in pending_link_ids


@pytest.mark.parametrize("query", ["", "?start_date=2020-01-01T00:00:00", "?start_date=2020-01-01T00:00:00%2B00:00"])
def test_default_visit_range_uses_utc(client: Client, monkeypatch: pytest.MonkeyPatch, query: str) -> None:
    class LocalClock(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> Self:
            if tz is None:
                result = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=4)
            else:
                result = datetime.now(tz)
            return cls.fromisoformat(result.isoformat())

    monkeypatch.setattr("shrunk.api.link.datetime", LocalClock)
    with dev_login(client, "user"):
        created = create_link(client, "Timezone regression", "https://example.com")
        assert created.json is not None
        assert client.get(f"/{created.json['alias']}").status_code == 302
        response = client.get(f"/api/core/link/{created.json['id']}/stats/visits{query}")
    assert response.status_code == 200
    assert response.json is not None
    assert len(response.json["visits"]) == 1
    assert response.json["visits"][0]["all_visits"] == 1


def test_visits(client: Client) -> None:  # pylint: disable=too-many-statements
    def assert_visits(url: str, total_visits: int, unique_visits: int) -> None:
        resp = client.get(url)
        assert resp.json is not None
        assert resp.status_code == 200
        assert resp.json["total_visits"] == total_visits
        assert resp.json["unique_visits"] == unique_visits

    with dev_login(client, "user"):
        resp = client.post(
            "/api/core/link",
            json={
                "title": "title",
                "long_url": "https://example.com",
            },
        )
        assert resp.json is not None
        assert resp.status_code == 201
        link_id = resp.json["id"]
        alias0 = resp.json["alias"]

        resp = client.get(f"/{alias0}")
        assert resp.status_code == 302
        resp = client.get(f"/{alias0}")
        resp = client.get(f"/{alias0}")

        # Get the link stats. Check that we have 3 visits and 1 unique visit
        assert_visits(f"/api/core/link/{link_id}/stats", 3, 1)

        # Get the anonymized visits, make sure they make sense
        resp = client.get(f"/api/core/link/{link_id}/visits")
        assert resp.status_code == 200
        assert resp.content_type == "text/csv"

        csv_data = resp.data.decode("utf-8")

        csv_reader = csv.DictReader(csv_data.splitlines())
        rows = list(csv_reader)
        assert len(rows) == 3
        assert all(row["link_id"] == link_id for row in rows)
        assert all(row["alias"] == alias0 for row in rows)

        # Get the visit stats data
        resp = client.get(f"/api/core/link/{link_id}/stats/visits")
        assert resp.json is not None
        assert resp.status_code == 200
        assert len(resp.json["visits"]) == 1
        assert resp.json["visits"][0]["first_time_visits"] == 1
        assert resp.json["visits"][0]["all_visits"] == 3

        resp = client.get(f"/api/core/link/{link_id}/stats/geoip")
        assert resp.status_code == 200

        resp = client.get(f"/api/core/link/{link_id}/stats/browser")
        assert resp.status_code == 200

        # Clear visits. Check that everything has gone back to 0
        resp = client.post(f"/api/core/link/{link_id}/clear_visits")
        assert resp.status_code == 204
        assert_visits(f"/api/core/link/{link_id}/stats", 0, 0)

        # When DNT is set, the right amount of unique visits are set
        resp = client.get(f"/{alias0}", headers={"DNT": "1"})
        assert resp.status_code == 302


def test_create_link_acl(client: Client) -> None:  # pylint: disable=too-many-statements
    """This test simulates the process of creating a link with ACL options and testing if the permissions works"""

    with dev_login(client, "facstaff"):

        def check_create(body: Dict[str, Any]) -> Tuple[Dict[str, Any], int]:
            resp = client.post("/api/core/link", json=body)
            assert resp.json is not None
            if "error" in resp.json:
                return resp.json, resp.status_code
            link_id = resp.json["id"]
            status = resp.status_code
            resp = client.get(f"/api/core/link/{link_id}")
            assert resp.json is not None
            return resp.json, status

        # make sure Editors are viewers
        link, status = check_create(
            {
                "title": "title",
                "long_url": "https://example.com",
                "editors": [{"_id": "DEV_ADMIN", "type": "netid"}],
            }
        )
        assert 200 <= status < 300
        assert len(link["editors"]) == 1

        # viewer not editor
        link, status = check_create(
            {
                "title": "title",
                "long_url": "https://example.com",
                "viewers": [{"_id": "DEV_ADMIN", "type": "netid"}],
            }
        )
        assert 200 <= status < 300
        assert len(link["viewers"]) == 1

        # deduplicate
        link, status = check_create(
            {
                "title": "title",
                "long_url": "https://example.com",
                "viewers": [
                    {"_id": "DEV_ADMIN", "type": "netid"},
                    {"_id": "DEV_ADMIN", "type": "netid"},
                ],
            }
        )
        assert 200 <= status < 300
        assert len(link["viewers"]) == 2

        # orgs must be objectid
        link, status = check_create(
            {
                "title": "title",
                "long_url": "https://example.com",
                "viewers": [{"_id": "DEV_ADMIN", "type": "org"}],
            }
        )
        assert status == 400
        assert "error" in link

        # orgs disallows invalid org
        link, status = check_create(
            {
                "title": "title",
                "long_url": "https://example.com",
                "viewers": [{"_id": "5fbed163b7202e4c33f01a93", "type": "org"}],
            }
        )
        assert status == 400
        assert "error" in link

        # org allows valid org
        resp = client.post("/api/core/org", json={"name": "testorg11"})
        assert resp.json is not None
        assert 200 <= resp.status_code <= 300
        _id = resp.json["id"]

        link, status = check_create(
            {
                "title": "title",
                "long_url": "https://example.com",
                "viewers": [{"_id": _id, "type": "org"}],
            }
        )
        assert 200 <= status <= 300
        assert len(link["viewers"]) == 1
        assert len(link["editors"]) == 0


def test_update_link_acl(client: Client) -> None:  # pylint: disable=too-many-statements
    """This test simulates the process of creating a link with ACL options and testing if the permissions works"""

    with dev_login(client, "facstaff"):
        resp = client.post(
            "/api/core/link",
            json={"title": "title", "long_url": "https://example.com"},
        )
        assert resp.json is not None
        assert 200 <= resp.status_code <= 300
        link_id = resp.json["id"]

        def mod_acl(action: str, entry: Dict[str, Any], acl: str) -> Tuple[Dict[str, Any], int]:
            resp = client.patch(
                f"/api/core/link/{link_id}/acl",
                json={"action": action, "acl": acl, "entry": entry},
            )
            print(resp.json)
            if resp.status_code >= 400:
                assert resp.json is not None
                return resp.json, resp.status_code
            status = resp.status_code
            resp = client.get(f"/api/core/link/{link_id}")
            assert resp.json is not None
            return resp.json, status

        owner = {"_id": "DEV_FACSTAFF", "type": "netid"}
        person = {"_id": "DEV_roofus", "type": "netid"}
        person2 = {"_id": "DEV_doofus", "type": "netid"}
        inv_org = {"_id": "not_obj_id", "type": "org"}
        inv_org2 = {"_id": "5fbed163b7202e4c33f01a93", "type": "org"}

        # add viewer
        link, status = mod_acl("add", person, "viewers")
        assert 200 <= status <= 300
        assert len(link["viewers"]) == 1
        assert len(link["editors"]) == 0

        # duplicates should be ignored
        link, status = mod_acl("add", person, "viewers")
        assert 200 <= status <= 300
        assert len(link["viewers"]) == 1
        assert len(link["editors"]) == 0

        # should be unable to add owner
        link, status = mod_acl("add", owner, "viewers")
        print(link)
        assert status == 204
        assert len(link["viewers"]) == 1
        assert len(link["editors"]) == 0

        # remove viewer works
        mod_acl("add", person2, "viewers")
        link, status = mod_acl("remove", person, "viewers")
        assert 200 <= status <= 300
        assert len(link["viewers"]) == 1
        assert len(link["editors"]) == 0
        # assert correct one is removed
        assert link["viewers"][0]["_id"] == person2["_id"]
        mod_acl("remove", person2, "viewers")

        # add editor adds viewer
        link, status = mod_acl("add", person, "editors")
        assert 200 <= status <= 300
        assert len(link["editors"]) == 1
        assert len(link["viewers"]) == 1
        # remove viewer removes editor
        link, status = mod_acl("remove", person, "viewers")
        assert 200 <= status <= 300
        assert len(link["viewers"]) == 0
        assert len(link["editors"]) == 0

        # remove editor doesn't remove viewer
        mod_acl("add", person, "editors")
        link, status = mod_acl("remove", person, "editors")
        assert 200 <= status <= 300
        assert len(link["viewers"]) == 1
        assert len(link["editors"]) == 0
        mod_acl("remove", person, "viewers")

        # remove nonexistant doesn't throw exception
        link, status = mod_acl("remove", person, "editors")
        assert status < 500
        assert len(link["viewers"]) == 0
        assert len(link["editors"]) == 0
        mod_acl("remove", person, "viewers")

        # add org invalid id rejected
        link, status = mod_acl("add", inv_org, "viewers")
        assert status == 400

        link, status = mod_acl("add", inv_org2, "viewers")
        assert status == 400

        # add valid org
        resp = client.post("/api/core/org", json={"name": "testorg11"})
        assert resp.json is not None
        assert 200 <= resp.status_code <= 300
        org_id = resp.json["id"]
        link, status = mod_acl("add", {"_id": org_id, "type": "org"}, "viewers")
        assert 200 <= status <= 300
        assert len(link["viewers"]) == 1
        assert len(link["editors"]) == 0

        _, status = mod_acl("remove", {"_id": org_id, "type": "org"}, "viewers")
        assert 200 <= status <= 300

        # add owner doesn't actually add them to the list

        link, status = mod_acl("add", {"_id": "DEV_FACSTAFF", "type": "netid"}, "editors")
        assert 200 <= status <= 300
        assert len(link["viewers"]) == 0
        assert len(link["editors"]) == 0


def test_acl(client: Client) -> None:  # pylint: disable=too-many-statements
    link_id = ""
    _alias = ""
    with dev_login(client, "admin"):
        # create org
        resp = client.post("/api/core/org", json={"name": "testorg12"})
        assert resp.json is not None
        assert 200 <= resp.status_code <= 300
        org_id = resp.json["id"]

        # add whitelisted to it
        netid = "DEV_FACSTAFF"  # todo, no whitelisted dev login
        resp = client.put(f"/api/core/org/{org_id}/member/{netid}")
        assert 200 <= resp.status_code <= 300

        # create link with editor: user, viewer: org
        resp = client.post(
            "/api/core/link",
            json={
                "title": "testlink2333",
                "long_url": "https://example.com",
                "editors": [{"_id": "DEV_USER", "type": "netid"}],
                "viewers": [{"_id": org_id, "type": "org"}],
            },
        )
        assert resp.json is not None
        assert 200 <= resp.status_code <= 300
        link_id = resp.json["id"]
        _alias = resp.json["alias"]

        resp = client.get(f"/api/core/link/{link_id}")

    permissions_table = [
        {
            "user": "user",  # editor
            "delete": False,
            "delete_alias": False,
            "clear_visits": False,
            "update_url": True,
            "update_acl": True,
            "create_alias": True,
            "get": True,
            "view_stats": True,
            "view_alias_stats": True,
        },
        {
            "user": "facstaff",  # viewer (shared through org)
            "delete": False,
            "delete_alias": False,
            "clear_visits": False,
            "update_url": False,
            "update_acl": False,
            "create_alias": False,
            "get": True,
            "view_stats": True,
            "view_alias_stats": True,
        },
        {
            "user": "power",  # not shared
            "delete": False,
            "delete_alias": False,
            "clear_visits": False,
            "update_url": False,
            "update_acl": False,
            "create_alias": False,
            "get": False,
            "view_stats": False,
            "view_alias_stats": False,
        },
    ]

    def assert_access(desired, code):
        if desired:
            assert 200 <= code <= 300
        else:
            assert code == 403

    for user in permissions_table:
        print(user["user"])

        with dev_login(client, user["user"]):
            resp = client.delete(f"/api/core/link/{link_id}")
            assert resp.status_code == 403

            resp = client.post(f"/api/core/link/{link_id}/clear_visits")
            assert resp.status_code == 403

            resp = client.patch(
                f"/api/core/link/{link_id}",
                json={"long_url": "https://example.com?rand=" + str(random.randrange(0, 1000))},
            )
            assert_access(user["update_url"], resp.status_code)

            resp = client.patch(
                f"/api/core/link/{link_id}/acl",
                json={
                    "entry": {
                        "_id": "DEV_roofus" + str(random.randrange(0, 1000)),
                        "type": "netid",
                    },
                    "acl": "viewers",
                    "action": "add",
                },
            )
            assert_access(user["update_acl"], resp.status_code)

            resp = client.get(f"/api/core/link/{link_id}")
            assert_access(user["get"], resp.status_code)

            for endpoint in [
                "stats",
                "stats/browser",
                "stats/geoip",
                "stats/visits",
                "visits",
            ]:
                resp = client.get(f"/api/core/link/{link_id}/{endpoint}")
                assert_access(user["view_stats"], resp.status_code)

    with dev_login(client, "admin"):
        client.post(
            "/api/core/link",
            json={
                "owner": {"_id": org_id, "type": "org"},
            },
        )
    with dev_login(client, "user"):  # test user org member permissions
        resp = client.delete(f"/api/core/link/{link_id}")
        assert resp.status_code == 403

        resp = client.post(f"/api/core/link/{link_id}/clear_visits")
        assert resp.status_code == 403

        resp = client.patch(
            f"/api/core/link/{link_id}",
            json={"long_url": "https://example.com?rand=" + str(random.randrange(0, 1000))},
        )
        assert_access(True, resp.status_code)

        resp = client.patch(
            f"/api/core/link/{link_id}/acl",
            json={
                "entry": {
                    "_id": "DEV_roofus" + str(random.randrange(0, 1000)),
                    "type": "netid",
                },
                "acl": "viewers",
                "action": "add",
            },
        )

        assert_access(True, resp.status_code)


def test_case_sensitive_duplicate_aliases(client: Client) -> None:
    """
    Ban the future use of creating case-sensitive aliases
    (https://gitlab.rutgers.edu/MaCS/OSS/shrunk/-/issues/205)
    """

    with dev_login(client, "admin"):
        resp = create_link(client, "title", "https://playvalorant.com/", alias="VALORANT")
        assert resp.json is not None
        assert resp.status_code == 201
        assert resp.json["alias"] == "valorant"

        resp = create_link(client, "title", "https://playvalorant.com/", alias="valorant")
        assert resp.status_code == 400


def test_revert_expiration_link(client: Client) -> None:
    with dev_login(client, "user"):
        # Add link with expiration time set 500 milliseconds in the future
        expiration_time = datetime.now(timezone.utc) + timedelta(milliseconds=500)
        resp = client.post(
            "/api/core/link",
            json={
                "title": "title",
                "long_url": "https://sample.com",
                "expiration_time": expiration_time.isoformat(),
            },
        )
        assert resp.json is not None

        assert resp.status_code == 201, "Failed to create link"
        link_id = resp.json["id"]

        # Restore link
        resp = client.post(f"/api/core/link/{link_id}/revert")
        assert resp.status_code == 204, "Failed to restore link"

        # Fetch link and ensure expiration time field is set to None
        resp = client.get(f"/api/core/link/{link_id}")
        assert resp.json is not None
        assert resp.status_code == 200, "Failed to fetch link"
        assert resp.json["expiration_time"] is None, "Expiration time is not None"


def test_revert_expiration_link_reserved_alias(client: Client, db: ShrunkClient) -> None:
    """revert_link reads info["is_tracking_pixel_link"] only when
    alias_is_reserved(alias) is True -- force that branch so it's actually
    exercised, since a normal (randomly generated) alias never is."""
    with dev_login(client, "admin"):
        resp = create_link(client, "title", "https://sample.com", alias="forcereserved")
        assert resp.json is not None
        assert resp.status_code == 201
        link_id = resp.json["id"]

        db.links.reserved_words.add("forcereserved")
        try:
            resp = client.post(f"/api/core/link/{link_id}/revert")
            assert_not_500(resp)
        finally:
            db.links.reserved_words.discard("forcereserved")


def test_visit_link_from_alias_with_caps(client: Client) -> None:
    with dev_login(client, "admin"):
        resp = client.post(
            "/api/core/link",
            json={
                "title": "title",
                "long_url": "https://sample.com",
                "alias": "minecraft",
            },
        )

        resp = client.get("/minecraft")
        assert resp.status_code == 302
        resp = client.get("/Minecraft")
        assert resp.status_code == 302
        resp = client.get("/MiNeCraft")
        assert resp.status_code == 302


def test_org_to_org_transfer(client: Client) -> None:
    with dev_login(client, "admin"):
        # Create two organizations
        resp = client.post("/api/core/org", json={"name": "org1"})
        assert resp.json is not None
        assert resp.status_code == 200
        org1_id = resp.json["id"]

        resp = client.post("/api/core/org", json={"name": "org2"})
        assert resp.json is not None
        assert resp.status_code == 200
        org2_id = resp.json["id"]

        # Create a link owned by org1
        resp = client.post(
            "/api/core/link",
            json={
                "long_url": "https://example.com",
                "org_id": org1_id,
            },
        )
        assert resp.json is not None
        assert resp.status_code == 201
        link_id = resp.json["id"]

        # Transfer ownership to org2
        resp = client.patch(
            f"/api/core/link/{link_id}",
            json={"owner": {"_id": org2_id, "type": "org"}},
        )
        assert resp.status_code == 204

        # Check that the link info reflects the new owner
        resp = client.get(f"/api/core/link/{link_id}")
        assert resp.json is not None
        assert resp.status_code == 200
        assert resp.json["owner"]["_id"] == org2_id
        assert resp.json["owner"]["type"] == "org"


def test_owner_transfer(client: Client) -> None:
    with dev_login(client, "admin"):
        resp = client.post("/api/core/org", json={"name": "testorg"})
        assert resp.json is not None
        assert resp.status_code == 200
        org_id = resp.json["id"]

        resp = client.post("/api/core/org", json={"name": "testorg2"})
        assert resp.json is not None
        assert resp.status_code == 200
        org2_id = resp.json["id"]

        resp = client.post(
            "/api/core/link",
            json={
                "title": "title",
                "long_url": "https://example.com",
                "org_id": org_id,
            },
        )
        assert resp.json is not None
        assert resp.status_code == 201
        link_id = resp.json["id"]

        client.post(f"/api/core/org/{org_id}/member/DEV_USER")

    with dev_login(client, "user"):
        # Attempt to transfer ownership to a user
        resp = client.patch(
            f"/api/core/link/{link_id}",
            json={"owner": {"_id": "DEV_USER", "type": "netid"}},
        )
        assert resp.status_code == 403

        # test transfer to org that user is not a member of
        resp = client.post("/api/core/link", json={"title": "title", "long_url": "https://example.com"})
        assert resp.json is not None
        assert resp.status_code == 201
        link_id2 = resp.json["id"]

        resp = client.patch(
            f"/api/core/link/{link_id2}",
            json={"owner": {"_id": org2_id, "type": "org"}},
        )
        assert resp.status_code == 403


def test_editor_cannot_transfer_ownership(client: Client) -> None:
    with dev_login(client, "admin"):
        resp = client.post(
            "/api/core/link",
            json={
                "title": "title",
                "long_url": "https://example.com",
                "editors": [{"_id": "DEV_USER", "type": "netid"}],
            },
        )
        assert resp.status_code == 201
        link_id = resp.json["id"]

    with dev_login(client, "user"):
        resp = client.patch(
            f"/api/core/link/{link_id}",
            json={"owner": {"_id": "DEV_USER", "type": "netid"}},
        )
        assert resp.status_code == 403

    with dev_login(client, "admin"):
        resp = client.get(f"/api/core/link/{link_id}")
        assert resp.status_code == 200
        assert resp.json["owner"] == {"_id": "DEV_ADMIN", "type": "netid"}


def test_bulk_transfer_to_netid(client: Client) -> None:
    with dev_login(client, "user"):
        resp = client.post("/api/core/link", json={"title": "one", "long_url": "https://example.com/one"})
        assert resp.status_code == 201
        link_id_one = resp.json["id"]

        resp = client.post("/api/core/link", json={"title": "two", "long_url": "https://example.com/two"})
        assert resp.status_code == 201
        link_id_two = resp.json["id"]

        resp = client.post(
            "/api/core/link/transfer_bulk",
            json={
                "link_ids": [link_id_one, link_id_two],
                "owner": {"_id": "DEV_FACSTAFF", "type": "netid"},
            },
        )
        assert resp.status_code == 204

    with dev_login(client, "admin"):
        for link_id in [link_id_one, link_id_two]:
            resp = client.get(f"/api/core/link/{link_id}")
            assert resp.status_code == 200
            assert resp.json["owner"]["_id"] == "DEV_FACSTAFF"
            assert resp.json["owner"]["type"] == "netid"


def test_bulk_transfer_to_org(client: Client, db: ShrunkClient) -> None:
    with dev_login(client, "admin"):
        resp = client.post("/api/core/org", json={"name": "bulk transfer org"})
        assert resp.status_code == 200
        org_id = resp.json["id"]
        resp = client.put(f"/api/core/org/{org_id}/member/DEV_USER")
        assert resp.status_code == 204

    with dev_login(client, "user"):
        resp = client.post(
            "/api/core/link",
            json={
                "title": "one",
                "long_url": "https://example.com/one",
                "editors": [{"_id": org_id, "type": "org"}],
                "viewers": [{"_id": org_id, "type": "org"}],
            },
        )
        assert resp.status_code == 201
        link_id_one = resp.json["id"]

        resp = client.post("/api/core/link", json={"title": "two", "long_url": "https://example.com/two"})
        assert resp.status_code == 201
        link_id_two = resp.json["id"]

        resp = client.post(
            "/api/core/link/transfer_bulk",
            json={
                "link_ids": [link_id_one, link_id_two],
                "owner": {"_id": org_id, "type": "org"},
            },
        )
        assert resp.status_code == 204

        for link_id in [link_id_one, link_id_two]:
            resp = client.get(f"/api/core/link/{link_id}")
            assert resp.status_code == 200
            assert resp.json["owner"]["_id"] == org_id
            assert resp.json["owner"]["type"] == "org"
            assert all(entry["_id"] != org_id for entry in resp.json["editors"])
            assert all(entry["_id"] != org_id for entry in resp.json["viewers"])

            link = db.links.get_link_info(ObjectId(link_id))
            transfer = link["ownership_transfer_history"][-1]
            assert transfer["from"] == {"_id": "DEV_USER", "type": "netid"}
            assert transfer["to"] == {"_id": ObjectId(org_id), "type": "org"}


def test_bulk_transfer_from_org_removes_new_owner_from_acls(client: Client, db: ShrunkClient) -> None:
    with dev_login(client, "admin"):
        resp = client.post("/api/core/org", json={"name": "bulk transfer source org"})
        assert resp.status_code == 200
        source_org_id = resp.json["id"]

        resp = client.post("/api/core/org", json={"name": "bulk transfer target org"})
        assert resp.status_code == 200
        target_org_id = resp.json["id"]

        destinations = [
            {"_id": "DEV_FACSTAFF", "type": "netid"},
            {"_id": target_org_id, "type": "org"},
        ]
        for index, destination in enumerate(destinations):
            resp = client.post(
                "/api/core/link",
                json={
                    "title": f"org transfer {index}",
                    "long_url": f"https://example.com/org-transfer-{index}",
                    "org_id": source_org_id,
                    "editors": [destination],
                    "viewers": [destination],
                },
            )
            assert resp.status_code == 201
            link_id = resp.json["id"]

            resp = client.post(
                "/api/core/link/transfer_bulk",
                json={"link_ids": [link_id], "owner": destination},
            )
            assert resp.status_code == 204

            resp = client.get(f"/api/core/link/{link_id}")
            assert resp.status_code == 200
            assert resp.json["owner"]["_id"] == destination["_id"]
            assert resp.json["owner"]["type"] == destination["type"]
            assert all(entry["_id"] != destination["_id"] for entry in resp.json["editors"])
            assert all(entry["_id"] != destination["_id"] for entry in resp.json["viewers"])
            assert any(entry["_id"] == source_org_id for entry in resp.json["editors"])
            assert any(entry["_id"] == source_org_id for entry in resp.json["viewers"])

            link = db.links.get_link_info(ObjectId(link_id))
            transfer = link["ownership_transfer_history"][-1]
            assert transfer["from"] == {
                "_id": ObjectId(source_org_id),
                "type": "org",
            }
            assert transfer["to"] == {
                "_id": (ObjectId(destination["_id"]) if destination["type"] == "org" else destination["_id"]),
                "type": destination["type"],
            }


def test_bulk_transfer_fails_without_partial_update(client: Client) -> None:
    with dev_login(client, "user"):
        resp = client.post("/api/core/link", json={"title": "allowed", "long_url": "https://example.com/allowed"})
        assert resp.status_code == 201
        allowed_link_id = resp.json["id"]

    with dev_login(client, "admin"):
        resp = client.post("/api/core/link", json={"title": "forbidden", "long_url": "https://example.com/forbidden"})
        assert resp.status_code == 201
        forbidden_link_id = resp.json["id"]

    with dev_login(client, "user"):
        resp = client.post(
            "/api/core/link/transfer_bulk",
            json={
                "link_ids": [allowed_link_id, forbidden_link_id],
                "owner": {"_id": "DEV_FACSTAFF", "type": "netid"},
            },
        )
        assert resp.status_code == 403
        assert forbidden_link_id in resp.json["failed_ids"]

        resp = client.get(f"/api/core/link/{allowed_link_id}")
        assert resp.status_code == 200
        assert resp.json["owner"]["_id"] == "DEV_USER"
        assert resp.json["owner"]["type"] == "netid"


def test_bulk_share_add_remove_and_idempotency(client: Client) -> None:
    entry = {"_id": "DEV_FACSTAFF", "type": "netid"}
    with dev_login(client, "user"):
        link_ids = []
        for suffix in ["one", "two"]:
            resp = create_link(client, suffix, f"https://example.com/bulk-share-{suffix}")
            assert resp.status_code == 201
            assert resp.json is not None
            link_ids.append(resp.json["id"])

        add_body = {
            "link_ids": link_ids,
            "entry": entry,
            "acl": "editors",
            "action": "add",
        }
        assert client.post("/api/core/link/acl_bulk", json=add_body).status_code == 204
        assert client.post("/api/core/link/acl_bulk", json=add_body).status_code == 204

        for link_id in link_ids:
            resp = client.get(f"/api/core/link/{link_id}")
            assert resp.status_code == 200
            assert resp.json is not None
            assert resp.json["editors"].count(entry) == 1
            assert resp.json["viewers"].count(entry) == 1

        resp = client.post(
            "/api/core/link/acl_bulk",
            json={
                "link_ids": link_ids,
                "entry": entry,
                "acl": "viewers",
                "action": "remove",
            },
        )
        assert resp.status_code == 204

        for link_id in link_ids:
            resp = client.get(f"/api/core/link/{link_id}")
            assert resp.json is not None
            assert entry not in resp.json["editors"]
            assert entry not in resp.json["viewers"]

        owner_entry = {"_id": "DEV_USER", "type": "netid"}
        resp = client.post(
            "/api/core/link/acl_bulk",
            json={
                "link_ids": link_ids,
                "entry": owner_entry,
                "acl": "viewers",
                "action": "add",
            },
        )
        assert resp.status_code == 204
        for link_id in link_ids:
            resp = client.get(f"/api/core/link/{link_id}")
            assert resp.json is not None
            assert owner_entry not in resp.json["viewers"]


def test_bulk_share_organization_as_org_member(client: Client) -> None:
    with dev_login(client, "admin"):
        resp = client.post("/api/core/org", json={"name": "bulk share owner org"})
        assert resp.status_code == 200
        assert resp.json is not None
        owner_org_id = resp.json["id"]
        assert client.put(f"/api/core/org/{owner_org_id}/member/DEV_USER").status_code == 204

        resp = client.post("/api/core/org", json={"name": "bulk share collaborator org"})
        assert resp.status_code == 200
        assert resp.json is not None
        collaborator_org_id = resp.json["id"]

        link_ids = []
        for suffix in ["one", "two"]:
            resp = client.post(
                "/api/core/link",
                json={
                    "title": suffix,
                    "long_url": f"https://example.com/org-bulk-share-{suffix}",
                    "org_id": owner_org_id,
                },
            )
            assert resp.status_code == 201
            assert resp.json is not None
            link_ids.append(resp.json["id"])

    with dev_login(client, "user"):
        resp = client.post(
            "/api/core/link/acl_bulk",
            json={
                "link_ids": link_ids,
                "entry": {"_id": collaborator_org_id, "type": "org"},
                "acl": "viewers",
                "action": "add",
            },
        )
        assert resp.status_code == 204

        for link_id in link_ids:
            resp = client.get(f"/api/core/link/{link_id}")
            assert resp.status_code == 200
            assert resp.json is not None
            assert any(entry["_id"] == collaborator_org_id for entry in resp.json["viewers"])

        resp = client.post(
            "/api/core/link/acl_bulk",
            json={
                "link_ids": link_ids,
                "entry": {"_id": str(ObjectId()), "type": "org"},
                "acl": "viewers",
                "action": "add",
            },
        )
        assert resp.status_code == 400


def test_bulk_actions_editor_and_global_admin_permissions(client: Client) -> None:
    collaborator = {"_id": "DEV_FACSTAFF", "type": "netid"}
    with dev_login(client, "user"):
        resp = create_link(client, "user owned", "https://example.com/admin-bulk-actions")
        assert resp.status_code == 201
        assert resp.json is not None
        user_link_id = resp.json["id"]

    with dev_login(client, "admin"):
        resp = client.post(
            "/api/core/link/acl_bulk",
            json={
                "link_ids": [user_link_id],
                "entry": collaborator,
                "acl": "viewers",
                "action": "add",
            },
        )
        assert resp.status_code == 204
        assert client.post("/api/core/link/delete_bulk", json={"link_ids": [user_link_id]}).status_code == 204

        resp = client.post(
            "/api/core/link",
            json={
                "title": "editor link",
                "long_url": "https://example.com/editor-bulk-actions",
                "editors": [{"_id": "DEV_USER", "type": "netid"}],
            },
        )
        assert resp.status_code == 201
        assert resp.json is not None
        editor_link_id = resp.json["id"]

    with dev_login(client, "user"):
        resp = client.post(
            "/api/core/link/acl_bulk",
            json={
                "link_ids": [editor_link_id],
                "entry": collaborator,
                "acl": "viewers",
                "action": "add",
            },
        )
        assert resp.status_code == 204

        resp = client.post("/api/core/link/delete_bulk", json={"link_ids": [editor_link_id]})
        assert resp.status_code == 403
        assert resp.json is not None
        assert resp.json["failed_ids"] == [editor_link_id]


def test_bulk_share_fails_without_partial_update(client: Client) -> None:
    entry = {"_id": "DEV_FACSTAFF", "type": "netid"}
    with dev_login(client, "user"):
        resp = create_link(client, "allowed", "https://example.com/bulk-share-allowed")
        assert resp.status_code == 201
        assert resp.json is not None
        allowed_link_id = resp.json["id"]

    with dev_login(client, "admin"):
        resp = create_link(client, "forbidden", "https://example.com/bulk-share-forbidden")
        assert resp.status_code == 201
        assert resp.json is not None
        forbidden_link_id = resp.json["id"]

    with dev_login(client, "user"):
        resp = client.post(
            "/api/core/link/acl_bulk",
            json={
                "link_ids": [allowed_link_id, forbidden_link_id],
                "entry": entry,
                "acl": "editors",
                "action": "add",
            },
        )
        assert resp.status_code == 403
        assert resp.json is not None
        assert resp.json["failed_ids"] == [forbidden_link_id]

        resp = client.get(f"/api/core/link/{allowed_link_id}")
        assert resp.json is not None
        assert entry not in resp.json["editors"]
        assert entry not in resp.json["viewers"]


def test_bulk_delete_owned_links(client: Client) -> None:
    with dev_login(client, "user"):
        link_ids = []
        for suffix in ["one", "two", "unselected"]:
            resp = create_link(client, suffix, f"https://example.com/bulk-delete-{suffix}")
            assert resp.status_code == 201
            assert resp.json is not None
            link_ids.append(resp.json["id"])

        resp = client.post("/api/core/link/delete_bulk", json={"link_ids": link_ids[:2]})
        assert resp.status_code == 204

    with dev_login(client, "admin"):
        for link_id in link_ids[:2]:
            resp = client.get(f"/api/core/link/{link_id}")
            assert resp.status_code == 200
            assert resp.json is not None
            assert resp.json["deleted"] is True
            assert resp.json["deletion_info"]["deleted_by"] == "DEV_USER"
            assert resp.json["deletion_info"]["delete_time"] is not None

        resp = client.get(f"/api/core/link/{link_ids[2]}")
        assert resp.status_code == 200
        assert resp.json is not None
        assert resp.json["deleted"] is False


def test_bulk_delete_org_permissions(client: Client) -> None:
    with dev_login(client, "admin"):
        resp = client.post("/api/core/org", json={"name": "bulk delete org"})
        assert resp.status_code == 200
        assert resp.json is not None
        org_id = resp.json["id"]
        assert client.put(f"/api/core/org/{org_id}/member/DEV_USER").status_code == 204

        resp = client.post(
            "/api/core/link",
            json={"title": "org link", "long_url": "https://example.com/org-delete", "org_id": org_id},
        )
        assert resp.status_code == 201
        assert resp.json is not None
        link_id = resp.json["id"]

    with dev_login(client, "user"):
        resp = client.post("/api/core/link/delete_bulk", json={"link_ids": [link_id]})
        assert resp.status_code == 403
        assert resp.json is not None
        assert resp.json["failed_ids"] == [link_id]

    with dev_login(client, "admin"):
        assert client.patch(f"/api/core/org/{org_id}/member/DEV_USER", json={"role": "admin"}).status_code == 204

    with dev_login(client, "user"):
        assert client.post("/api/core/link/delete_bulk", json={"link_ids": [link_id]}).status_code == 204


def test_bulk_delete_fails_without_partial_update(client: Client) -> None:
    with dev_login(client, "user"):
        resp = create_link(client, "allowed", "https://example.com/bulk-delete-allowed")
        assert resp.status_code == 201
        assert resp.json is not None
        allowed_link_id = resp.json["id"]

    with dev_login(client, "admin"):
        resp = create_link(client, "forbidden", "https://example.com/bulk-delete-forbidden")
        assert resp.status_code == 201
        assert resp.json is not None
        forbidden_link_id = resp.json["id"]

    with dev_login(client, "user"):
        resp = client.post(
            "/api/core/link/delete_bulk",
            json={"link_ids": [allowed_link_id, forbidden_link_id]},
        )
        assert resp.status_code == 403
        assert resp.json is not None
        assert resp.json["failed_ids"] == [forbidden_link_id]

        resp = client.get(f"/api/core/link/{allowed_link_id}")
        assert resp.status_code == 200
        assert resp.json is not None
        assert resp.json["deleted"] is False


@pytest.mark.parametrize(
    ("endpoint", "error_message"),
    [
        ("acl_bulk", "Unable to share one or more links."),
        ("delete_bulk", "Unable to delete one or more links."),
    ],
)
def test_bulk_link_actions_validate_link_ids(client: Client, endpoint: str, error_message: str) -> None:
    with dev_login(client, "user"):
        resp = create_link(client, "validation", f"https://example.com/{endpoint}-validation")
        assert resp.status_code == 201
        assert resp.json is not None
        link_id = resp.json["id"]

        extra_fields = {}
        if endpoint == "acl_bulk":
            extra_fields = {
                "entry": {"_id": "DEV_FACSTAFF", "type": "netid"},
                "acl": "viewers",
                "action": "add",
            }

        for body in [{}, {"link_ids": [link_id], **extra_fields, "unexpected": True}]:
            assert client.post(f"/api/core/link/{endpoint}", json=body).status_code == 400

        for link_ids in [[], [link_id, link_id]]:
            resp = client.post(
                f"/api/core/link/{endpoint}",
                json={"link_ids": link_ids, **extra_fields},
            )
            assert resp.status_code == 400

        invalid_id = "not-an-object-id"
        resp = client.post(
            f"/api/core/link/{endpoint}",
            json={"link_ids": [invalid_id], **extra_fields},
        )
        assert resp.status_code == 403
        assert resp.json == {"errors": [error_message], "failed_ids": [invalid_id]}

        missing_id = str(ObjectId())
        resp = client.post(
            f"/api/core/link/{endpoint}",
            json={"link_ids": [missing_id], **extra_fields},
        )
        assert resp.status_code == 403
        assert resp.json == {"errors": [error_message], "failed_ids": [missing_id]}


def test_create_link_as_guest(client: Client) -> None:
    """Test that a guest link is automatically owned by the guest user's org."""

    org_id = setup_guest_user(client)
    with dev_login(client, "guest"):
        resp = client.post(
            "/api/core/link",
            json={
                "title": "title",
                "long_url": "https://example.com",
            },
        )
        assert resp.json is not None

        assert resp.status_code == 201

        link_id = resp.json["id"]
        resp = client.get(f"/api/core/link/{link_id}")
        assert resp.json is not None
        assert resp.status_code == 200
        assert resp.json["owner"]["_id"] == org_id
        assert resp.json["owner"]["type"] == "org"


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("?param1=value1", "https://example.com?param1=value1"),
        (
            "?param1=value1&param2=value2",
            "https://example.com?param1=value1&param2=value2",
        ),
        ("", "https://example.com"),
        ("?mid=1&uid=2", "https://example.com"),
        ("?uid=1&amp;hello=123", "https://example.com?hello=123"),
        ("?mid=12345", "https://example.com"),
    ],
)
def test_link_redirect_query_params(client: Client, query: str, expected: str) -> None:
    """Test that query parameters are preserved during link redirection."""

    with dev_login(client, "admin"):
        resp = client.post(
            "/api/core/link",
            json={
                "title": "title",
                "long_url": "https://example.com",
            },
        )
        assert resp.json is not None
        assert resp.status_code == 201
        alias = resp.json["alias"]

    resp = client.get(f"/{alias}{query}")
    assert resp.status_code == 302
    redirected_url = resp.headers["Location"]
    assert redirected_url == expected


def test_same_alias_multiple_link(app: Flask) -> None:
    def _create_link_helper(alias: str, results: list) -> None:
        client = app.test_client()
        with dev_login(client, "admin"):
            resp = create_link(client, "title", "https://osu.ppy.sh", alias=alias)
            results.append(resp.status_code)

    results: list = []
    threads = [threading.Thread(target=_create_link_helper, args=("osugame", results)) for i in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(results) == 3
    assert results.count(201) == 1
    assert results.count(400) == 2


def test_create_second_link_with_deleted_alias(client: Client) -> None:
    with dev_login(client, "admin"):
        resp = create_link(
            client,
            "title",
            "https://www.instagram.com/reel/DV9CIqegXN_/?igsh=cTB6bnYxdHF3NHYz",
            alias="funny",
        )
        assert resp.json is not None
        assert resp.status_code == 201
        link_id = resp.json["id"]

        resp = client.delete(f"/api/core/link/{link_id}")
        assert resp.status_code == 204

        # Create a new link with the same alias
        resp = create_link(client, "new title", "https://example.com", alias="funny")
        assert resp.json is not None
        assert resp.status_code == 201
        assert resp.json["alias"] == "funny"


@pytest.mark.parametrize("permission", ["user", "power"])
@pytest.mark.parametrize("blocked_suffix", ["", "?x=1", "#section", ":443/path"])
def test_blocklist_registration_and_link_updates_share_hostname_policy(
    client: Client, app: Flask, monkeypatch: pytest.MonkeyPatch, permission: str, blocked_suffix: str
) -> None:
    def unavailable(*_args: Any, **_kwargs: Any) -> None:
        raise requests.Timeout("Simulated HEAD failure")

    monkeypatch.setattr("requests.head", unavailable)
    monkeypatch.setattr(getattr(app, "client").security, "security_measures_on", False)
    blocked = "https://one.blocked.example.test"
    encoded = base64.b32encode((blocked + blocked_suffix).encode()).decode()
    with dev_login(client, "admin"):
        assert client.put(f"/api/core/role/blocked_url/entity/{encoded}", json={}).status_code == 204
        grants = client.get("/api/core/role/blocked_url/entity").json
        assert grants is not None
        assert [grant["entity"] for grant in grants["entities"]] == ["example.test"]
    with dev_login(client, permission):
        allowed = create_link(client, "Allowed control", "https://allowed.other.test/path")
        assert allowed.status_code == 201
        assert allowed.json is not None
        for suffix in ["", "?x=1", "#section", ":443/path"]:
            candidate = "https://another.example.test" + suffix
            assert create_link(client, "Blocked sibling", candidate).status_code == 403
            rejected = client.patch(f"/api/core/link/{allowed.json['id']}", json={"long_url": candidate})
            assert rejected.status_code == 400
            assert rejected.json is not None
            assert rejected.json["error"]["code"] == "INVALID_LONG_URL"
        unchanged = client.get(f"/api/core/link/{allowed.json['id']}")
        assert unchanged.json is not None
        assert unchanged.json["long_url"] == "https://allowed.other.test/path"
    with dev_login(client, "admin"):
        # The admin UI revokes the normalized entity returned by the list API.
        normalized = base64.b32encode(b"example.test").decode()
        assert client.delete(f"/api/core/role/blocked_url/entity/{normalized}").status_code == 204
        assert client.get("/api/core/role/blocked_url/entity").json == {"entities": []}
    with dev_login(client, permission):
        assert create_link(client, "Unblocked", blocked + blocked_suffix).status_code == 201


@pytest.mark.parametrize("url", ["https://[broken", "https://example.test\uff0fother.test"])
def test_malformed_authority_is_rejected_without_server_error(
    client: Client, app: Flask, monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    def unavailable(*_args: Any, **_kwargs: Any) -> None:
        raise requests.Timeout("Simulated HEAD failure")

    monkeypatch.setattr("requests.head", unavailable)
    monkeypatch.setattr(getattr(app, "client").security, "security_measures_on", False)
    with dev_login(client, "user"):
        allowed = create_link(client, "Allowed control", "https://allowed.example.test/path")
        assert allowed.status_code == 201
        assert allowed.json is not None
        rejected = create_link(client, "Malformed authority", url)
        assert rejected.status_code == 403
        assert rejected.json is not None
        assert rejected.json["error"]["code"] == "INVALID_LONG_URL"
        updated = client.patch(f"/api/core/link/{allowed.json['id']}", json={"long_url": url})
        assert updated.status_code == 400
        assert updated.json is not None
        assert updated.json["error"]["code"] == "INVALID_LONG_URL"
        encoded = base64.b32encode(url.encode()).decode()
        validated = client.get(f"/api/core/link/validate_long_url/{encoded}")
        assert validated.status_code == 200
        assert validated.json is not None
        assert validated.json["valid"] is False


@pytest.mark.parametrize("permission", ["user", "power"])
@pytest.mark.parametrize(
    ("legacy_entity", "base_url"),
    [
        ("blocked.example.test:443", "https://blocked.example.test"),
        ("blocked.example.test?x=1", "https://blocked.example.test"),
        ("blocked.example.test#section", "https://blocked.example.test"),
        ("LOCALHOST", "http://LOCALHOST"),
        ("[2001:DB8::1]", "https://[2001:DB8::1]"),
    ],
)
def test_legacy_blocklist_records_can_be_listed_and_revoked_exactly(
    client: Client, app: Flask, monkeypatch: pytest.MonkeyPatch, legacy_entity: str, base_url: str, permission: str
) -> None:
    def unavailable(*_args: Any, **_kwargs: Any) -> None:
        raise requests.Timeout("Simulated HEAD failure")

    monkeypatch.setattr("requests.head", unavailable)
    database = getattr(app, "client")
    monkeypatch.setattr(database.security, "security_measures_on", False)
    url = base_url + "/path"
    with dev_login(client, permission):
        created = create_link(client, "Pre-upgrade link", url)
        assert created.status_code == 201
        assert created.json is not None
        link_id = created.json["id"]
    # Seed the exact shape stored before hostname parsing was corrected.
    database.db.grants.insert_many(
        [
            {"role": "blocked_url", "entity": legacy_entity, "granted_by": "DEV_ADMIN"},
            {"role": "blocked_url", "entity": "unrelated.test", "granted_by": "DEV_ADMIN"},
            {"role": "blacklisted", "entity": legacy_entity, "granted_by": "DEV_ADMIN"},
        ]
    )
    database.links.block_urls([ObjectId(link_id)])
    with dev_login(client, permission):
        for suffix in ["", "?x=1", "#section", ":443/path"]:
            assert create_link(client, "Still blocked", base_url + suffix).status_code == 403
        assert client.get(f"/api/core/link/{link_id}").status_code == 404
        encoded = base64.b32encode(legacy_entity.encode()).decode()
        assert client.delete(f"/api/core/role/blocked_url/entity/{encoded}").status_code == 403
    with dev_login(client, "admin"):
        listed = client.get("/api/core/role/blocked_url/entity")
        assert listed.status_code == 200
        assert listed.json is not None
        raw_entity = next(g["entity"] for g in listed.json["entities"] if g["entity"] == legacy_entity)
        encoded = base64.b32encode(raw_entity.encode()).decode()
        assert client.delete(f"/api/core/role/blocked_url/entity/{encoded}").status_code == 204
        remaining = client.get("/api/core/role/blocked_url/entity")
        assert remaining.json is not None
        assert [g["entity"] for g in remaining.json["entities"]] == ["unrelated.test"]
        assert database.db.grants.count_documents({"role": "blacklisted", "entity": legacy_entity}) == 1
    with dev_login(client, permission):
        restored = client.get(f"/api/core/link/{link_id}")
        assert restored.status_code == 200
        assert restored.json is not None
        assert restored.json["long_url"] == url
        assert create_link(client, "Recreated", url).status_code == 201
        assert create_link(client, "Unrelated still blocked", "https://unrelated.test").status_code == 403


@pytest.mark.parametrize(
    "url", ["http://LOCALHOST/path", "https://[2001:DB8::1]/path", "https://ONE.EXAMPLE.TEST/path"]
)
def test_new_block_and_unblock_restore_uppercase_urls(
    client: Client, app: Flask, monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    def unavailable(*_args: Any, **_kwargs: Any) -> None:
        raise requests.Timeout("Simulated HEAD failure")

    monkeypatch.setattr("requests.head", unavailable)
    monkeypatch.setattr(getattr(app, "client").security, "security_measures_on", False)
    with dev_login(client, "user"):
        created = create_link(client, "Before block", url)
        assert created.status_code == 201
        assert created.json is not None
        link_id = created.json["id"]
    with dev_login(client, "admin"):
        encoded = base64.b32encode(url.encode()).decode()
        assert client.put(f"/api/core/role/blocked_url/entity/{encoded}", json={}).status_code == 204
    with dev_login(client, "user"):
        assert client.get(f"/api/core/link/{link_id}").status_code == 404
        assert create_link(client, "Blocked", url).status_code == 403
    with dev_login(client, "admin"):
        listed = client.get("/api/core/role/blocked_url/entity")
        assert listed.json is not None
        encoded = base64.b32encode(listed.json["entities"][0]["entity"].encode()).decode()
        assert client.delete(f"/api/core/role/blocked_url/entity/{encoded}").status_code == 204
    with dev_login(client, "user"):
        assert client.get(f"/api/core/link/{link_id}").status_code == 200
        assert create_link(client, "After unblock", url).status_code == 201


@pytest.mark.parametrize(
    ("url", "legacy", "canonical"),
    [
        ("http://LOCALHOST/path", "LOCALHOST", "localhost"),
        ("https://[2001:DB8::1]/path", "[2001:DB8::1]", "2001:db8::1"),
        ("https://blocked.example.test/path", "blocked.example.test:443", "example.test"),
    ],
)
def test_revoking_one_block_keeps_other_applicable_blocks(
    client: Client, app: Flask, monkeypatch: pytest.MonkeyPatch, url: str, legacy: str, canonical: str
) -> None:
    def unavailable(*_args: Any, **_kwargs: Any) -> None:
        raise requests.Timeout("Simulated HEAD failure")

    monkeypatch.setattr("requests.head", unavailable)
    database = getattr(app, "client")
    monkeypatch.setattr(database.security, "security_measures_on", False)
    with dev_login(client, "user"):
        created = create_link(client, "Before block", url)
        assert created.status_code == 201
        assert created.json is not None
        link_id = created.json["id"]
    database.db.grants.insert_many(
        [{"role": "blocked_url", "entity": e, "granted_by": "DEV_ADMIN"} for e in [legacy, canonical]]
    )
    database.links.block_urls([ObjectId(link_id)])
    with dev_login(client, "admin"):
        encoded = base64.b32encode(legacy.encode()).decode()
        assert client.delete(f"/api/core/role/blocked_url/entity/{encoded}").status_code == 204
    with dev_login(client, "user"):
        assert client.get(f"/api/core/link/{link_id}").status_code == 404
        assert create_link(client, "Still blocked", url).status_code == 403
    with dev_login(client, "admin"):
        encoded = base64.b32encode(canonical.encode()).decode()
        assert client.delete(f"/api/core/role/blocked_url/entity/{encoded}").status_code == 204
    with dev_login(client, "user"):
        assert client.get(f"/api/core/link/{link_id}").status_code == 200
        assert create_link(client, "After last unblock", url).status_code == 201


def test_redirect_service_hosts_and_custom_domain(client: Client, app: Flask) -> None:
    with dev_login(client, "admin"):
        result = create_link(client, "Host regression", "https://example.com", alias="host-check")
        assert result.status_code == 201
    getattr(app, "client").db.urls.update_one({"alias": "host-check"}, {"$set": {"domain": "custom"}})
    for host in (
        "go-uat.rutgers.edu",
        "GO-UAT.RUTGERS.EDU.:443",
        "go.rutgers.edu",
        "shrunk.rutgers.edu",
        "custom.example.org",
    ):
        response = client.get("/host-check?qa=one", headers={"Host": host})
        assert response.status_code == 302, host
        assert response.headers["Location"] == "https://example.com?qa=one"
    for host in ("different.example.org", "go-uat.example.org"):
        assert client.get("/host-check", headers={"Host": host}).status_code == 404
