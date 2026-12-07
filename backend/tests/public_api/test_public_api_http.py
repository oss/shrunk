from typing import List

import pytest
from bson.objectid import ObjectId
from httpx import Client

from tests.util import assert_is_response_valid, dev_login


@pytest.mark.parametrize(
    ("permissions", "expect_pass"),
    [
        (
            [
                "read:users",
                "read:links",
                "create:links",
                "read:tracking-pixels",
                "create:tracking-pixels",
            ],
            True,
        ),
        (["read:links", "create:links"], True),
        (["nonexist"], False),
        (["read:links", "nonexist"], False),
        (["nonexist", "read:links"], False),
        ([], False),
    ],
)
def test_create_access_token_permissions(http_client: Client, permissions: List[str], expect_pass: bool) -> None:
    with dev_login(http_client, "admin"):
        resp = http_client.post("/api/core/org", json={"name": "test123"})
        org_id = resp.json()["id"]

        resp = http_client.post(
            "/api/core/org/access_token",
            json={
                "title": "title",
                "description": "description",
                "permissions": permissions,
                "organizationId": org_id,
            },
        )
        if expect_pass:
            assert resp.status_code == 201
        else:
            assert resp.status_code == 400

        resp = http_client.post(
            "/api/core/org/access_token",
            json={
                "title": "title",
                "description": "description",
                "permissions": permissions,
            },
        )
        if expect_pass:
            assert resp.status_code == 201
        else:
            assert resp.status_code == 400


def test_external_api_endpoints(http_client: Client) -> None:
    with dev_login(http_client, "admin"):
        resp = http_client.post("/api/core/org", json={"name": "test123"})
        org_id = resp.json()["id"]

        resp = http_client.post("/api/core/org", json={"name": "test345"})
        invalid_org_id = resp.json()["id"]

        # attempt endpoint with missing permissions

        resp = http_client.post(
            "/api/core/org/access_token",
            json={
                "title": "title",
                "description": "description",
                "permissions": ["read:links", "create:links"],
                "organizationId": org_id,
            },
        )
        token = resp.json()["access_token"]

        resp = http_client.get("/api/v1/users", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 403

        resp = http_client.post(
            "/api/core/org/access_token",
            json={
                "title": "title",
                "description": "description",
                "permissions": [
                    "read:users",
                    "read:organizations",
                    "read:links",
                    "create:links",
                    "read:tracking-pixels",
                    "create:tracking-pixels",
                ],
                "organizationId": org_id,
            },
        )
        token = resp.json()["access_token"]
        invalid_token = "9b598e36-839c-4f94-8a72-38892b0d74dc"

        # attempt invalid token
        resp = http_client.get("/api/v1/users", headers={"Authorization": f"Bearer {invalid_token}"})
        assert resp.status_code == 401

        # attempt users with regular access token
        resp = http_client.get("/api/v1/users", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 403

        # attempt invalid org_id assoicated with token

        create_link_payload_invalid = {
            "title": "My API Link",
            "long_url": "https://example.com",
            "organization_id": invalid_org_id,
        }

        resp = http_client.post(
            "/api/v1/links",
            json=create_link_payload_invalid,
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 403

        # create link endpoint
        create_link_payload = {
            "title": "My API Link",
            "long_url": "https://example.com",
            "organization_id": org_id,
        }

        resp = http_client.post(
            "/api/v1/links",
            json=create_link_payload,
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 201
        link_id = resp.json()["id"]
        # get link by id endpoint
        resp = http_client.get(
            f"/api/v1/links/{org_id}/{link_id}",
            headers={"Authorization": f"Bearer {token}"},
        )

        assert resp.status_code == 200
        assert resp.json()["_id"] == link_id
        assert resp.json()["owner"]["_id"] == org_id

        # get org links endpoint
        resp = http_client.get(
            f"/api/v1/organizations/{org_id}/links",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200

        # create tracking pixel endpoint
        create_tp_payload = {
            "title": "My Tracking Pixel",
            "organization_id": org_id,
        }
        resp = http_client.post(
            "/api/v1/tracking-pixels",
            json=create_tp_payload,
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 201
        tp_link_id = resp.json()["id"]

        # get tracking pixel by id endpoint
        resp = http_client.get(
            f"/api/v1/tracking-pixels/{org_id}/{tp_link_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200
        assert resp.json()["_id"] == tp_link_id
        assert resp.json()["owner"]["_id"] == org_id

        # get org tracking pixels endpoint
        resp = http_client.get(
            f"/api/v1/tracking-pixels/{org_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200

        # get all organizations
        resp = http_client.get(
            "/api/v1/organizations",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 403

        # get all organizations of a user
        resp = http_client.get(
            "/api/v1/organizations/DEV_ADMIN",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 403

        # get qr code of a link
        resp = http_client.get(
            f"/api/v1/links/{link_id}/qrcode",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200

        # with super token test endpoints
        resp = http_client.post(
            "/api/core/org/access_token",
            json={
                "title": "title",
                "description": "description",
                "permissions": [
                    "read:users",
                    "read:links",
                    "create:links",
                    "read:tracking-pixels",
                    "create:tracking-pixels",
                    "read:organizations",
                    "create:organizations",
                ],
            },
        )
        token = resp.json()["access_token"]

        resp = http_client.get("/api/v1/users", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 200

        # create link within organization
        resp = http_client.post(
            "/api/v1/links",
            json=create_link_payload,
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 201

        # create link for netid
        create_link_payload = {
            "title": "My API Link",
            "long_url": "https://example.com",
            "owner_netid": "DEV_FACSTAFF",
        }
        resp = http_client.post(
            "/api/v1/links",
            json=create_link_payload,
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 201

        # get link
        resp = http_client.get(
            f"/api/v1/links/{resp.json()['id']}",
            headers={"Authorization": f"Bearer {token}"},
        )

        assert resp.status_code == 200

        resp = http_client.get(
            f"/api/v1/organizations/{org_id}/links",
            headers={"Authorization": f"Bearer {token}"},
        )

        assert resp.status_code == 200

        resp = http_client.get(
            f"/api/v1/links/{org_id}/{link_id}",
            headers={"Authorization": f"Bearer {token}"},
        )

        assert resp.status_code == 200

        resp = http_client.get(
            f"/api/v1/organizations/{org_id}/links/{link_id}",
            headers={"Authorization": f"Bearer {token}"},
        )

        assert resp.status_code == 200

        resp = http_client.post(
            "/api/v1/tracking-pixels",
            json=create_tp_payload,
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 201

        resp = http_client.get(
            f"/api/v1/tracking-pixels/{org_id}",
            headers={"Authorization": f"Bearer {token}"},
        )

        assert resp.status_code == 200

        resp = http_client.get(
            f"/api/v1/tracking-pixels/{org_id}/{tp_link_id}",
            headers={"Authorization": f"Bearer {token}"},
        )

        assert resp.status_code == 200

        resp = http_client.get(
            "/api/v1/organizations",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200

        resp = http_client.get(
            "/api/v1/organizations/DEV_ADMIN",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200
        assert all("role" in org for org in resp.json()["organizations"])

        resp = http_client.get(
            f"/api/v1/links/{link_id}/qrcode",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200

        resp = http_client.post(
            "/api/v1/organizations",
            json={"name": "testyyyy", "owner_netid": "DEV_ADMIN"},
            headers={"Authorization": f"Bearer {token}"},
        )

        assert resp.status_code == 201


def test_get_user_accessible_links_requires_supertoken(http_client: Client) -> None:
    with dev_login(http_client, "admin"):
        resp = http_client.post("/api/core/org", json={"name": "test-accessible-links"})
        org_id = resp.json()["id"]

        resp = http_client.post(
            "/api/core/org/access_token",
            json={
                "title": "title",
                "description": "description",
                "permissions": ["read:links"],
                "organizationId": org_id,
            },
        )
        org_token = resp.json()["access_token"]

        resp = http_client.get(
            "/api/v1/users/DEV_ADMIN/links",
            headers={"Authorization": f"Bearer {org_token}"},
        )

        assert resp.status_code == 403
        assert resp.json()["error"]["code"] == "INSUFFICIENT_PERMISSIONS"


def test_get_user_accessible_links_requires_read_links_permission(http_client: Client) -> None:
    with dev_login(http_client, "admin"):
        resp = http_client.post(
            "/api/core/org/access_token",
            json={
                "title": "title",
                "description": "description",
                "permissions": ["read:users"],
            },
        )
        token = resp.json()["access_token"]

        resp = http_client.get(
            "/api/v1/users/DEV_ADMIN/links",
            headers={"Authorization": f"Bearer {token}"},
        )

        assert resp.status_code == 403


def test_get_user_accessible_links_rejects_invalid_netid(http_client: Client) -> None:
    with dev_login(http_client, "admin"):
        resp = http_client.post(
            "/api/core/org/access_token",
            json={
                "title": "title",
                "description": "description",
                "permissions": ["read:links"],
            },
        )
        token = resp.json()["access_token"]

        resp = http_client.get(
            "/api/v1/users/not-a-valid-netid/links",
            headers={"Authorization": f"Bearer {token}"},
        )

        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "INVALID_NETID"


def test_get_valid_access_permissions(http_client: Client) -> None:
    with dev_login(http_client, "admin"):
        resp = http_client.get("/api/core/org/valid-permissions")
        assert_is_response_valid(resp)

        assert isinstance(resp.json()["permissions"], list)


# ---------------------------------------------------------------------------
# PATCH /api/v1/links/<link_id>  (update link)
# ---------------------------------------------------------------------------


def test_update_link_returns_404_for_nonexistent(http_client: Client) -> None:
    with dev_login(http_client, "admin"):
        resp = http_client.post(
            "/api/core/org/access_token",
            json={
                "title": "title",
                "description": "description",
                "permissions": ["update:links"],
            },
        )
        token = resp.json()["access_token"]

        fake_id = str(ObjectId())
        resp = http_client.patch(
            f"/api/v1/links/{fake_id}",
            json={"deleted": False},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "NO_SUCH_OBJECT"


# ---------------------------------------------------------------------------
# who- org filtering in GET /api/v1/organizations
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# who- link filtering in GET /api/v1/users/<netid>/links
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Session API who- link guards (link.py)
# ---------------------------------------------------------------------------
