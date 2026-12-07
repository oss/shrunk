# admin.get_endpoint_stats      GET      /api/core/admin/stats/endpoint
# admin.get_overview_stats      POST     /api/core/admin/stats/overview

from datetime import datetime, timezone, timedelta

from httpx import Client

from tests.util import dev_login, create_link

import pytest


def test_endpoint_stats(http_client: Client) -> None:
    with dev_login(http_client, "admin"):
        resp = http_client.get("/api/core/admin/stats/endpoint")
        assert resp.json() is not None
        assert resp.status_code == 200
        assert "stats" in resp.json()
        assert isinstance(resp.json()["stats"], list)


def test_endpoint_stats_unauthorized(http_client: Client) -> None:
    with dev_login(http_client, "user"):
        resp = http_client.get("/api/core/admin/stats/endpoint")
        assert resp.status_code == 403


def test_overview_stats(http_client: Client) -> None:
    with dev_login(http_client, "admin"):
        resp = http_client.post("/api/core/admin/stats/overview", json={})
        assert resp.status_code == 200


def test_overview_stats_range(http_client: Client) -> None:
    with dev_login(http_client, "admin"):
        end = datetime.now(timezone.utc)
        begin = end - timedelta(days=2)
        resp = http_client.post(
            "/api/core/admin/stats/overview",
            json={
                "range": {
                    "begin": begin.isoformat(),
                    "end": end.isoformat(),
                },
            },
        )
        assert resp.status_code == 200


def test_overview_stats_unauthorized(http_client: Client) -> None:
    with dev_login(http_client, "user"):
        resp = http_client.post("/api/core/admin/stats/overview", json={})
        assert resp.status_code == 403


def test_user_overview_stats(http_client: Client) -> None:
    with dev_login(http_client, "admin"):
        create_link(http_client, "title", "https://example.com")
        resp = http_client.post("/api/core/user/all", json={"operations": []})
        assert resp.json() is not None
        assert resp.status_code == 200
        response_data = resp.json()
        assert len(response_data["users"]) == 1
        user = response_data["users"][0]

        assert "netid" in user
        assert "organizations" in user
        assert "roles" in user
        assert "linksCreated" in user
        assert user["linksCreated"] == 1
