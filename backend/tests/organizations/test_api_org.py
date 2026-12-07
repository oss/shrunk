from typing import List

import pytest
from httpx import Client

from tests.util import dev_login, assert_is_response_valid, setup_guest_user


def test_rename_org(http_client: Client) -> None:
    """Tests that an org can successfully be renamed."""
    with dev_login(http_client, "admin"):
        # Create an org
        resp = http_client.post("/api/core/org", json={"name": "testorg12"})
        assert resp.json() is not None
        org_id = resp.json()["id"]
        assert 200 <= resp.status_code <= 300

        # Create the second test org
        resp = http_client.post("api/core/org", json={"name": "renameorgtest"})
        assert resp.json() is not None
        org_rename_test_id = resp.json()["id"]
        org_rename_test_name = resp.json()["name"]
        assert 200 <= resp.status_code <= 300

        new_name = "testorgkevinwashere"

        # Test that user can successful rename the org
        resp = http_client.put(f"/api/core/org/{org_id}/rename/{new_name}")
        assert 200 <= resp.status_code <= 300

        # Get the org name of org_id and check if it has changed
        resp = http_client.get(f"/api/core/org/{org_id}")
        assert resp.json() is not None
        assert 200 <= resp.status_code <= 300
        assert resp.json()["name"] == new_name

        # Check that we cannot rename the org to an org that already exists
        resp = http_client.put(f"/api/core/org/{org_rename_test_id}/rename/{org_rename_test_name}")
        assert resp.status_code == 403

        # Test that renaming an org that doesn't exist won't work
        resp = http_client.put(f"/api/core/org/THISORGDOESN'TEXIST/rename/{org_rename_test_id}")
        assert resp.status_code == 404


def test_rename_org_permissions(http_client: Client) -> None:
    """Only organization managers and global admins may rename."""
    with dev_login(http_client, "admin"):
        # Create an org
        resp = http_client.post("/api/core/org", json={"name": "testorg12"})
        assert resp.json() is not None
        assert 200 <= resp.status_code <= 300
        org_id = resp.json()["id"]

    with dev_login(http_client, "user"):
        # Check that can't rename the org
        resp = http_client.put(f"/api/core/org/{org_id}/rename/kevinwasheretestrename")
        assert resp.status_code == 403

    with dev_login(http_client, "admin"):
        resp = http_client.put(f"/api/core/org/{org_id}/member/DEV_USER")
        assert resp.status_code == 204

    with dev_login(http_client, "user"):
        resp = http_client.put(f"/api/core/org/{org_id}/rename/kevinwasheretestrename")
        assert resp.status_code == 403
        assert http_client.get(f"/api/core/org/{org_id}").json()["name"] == "testorg12"


def test_restrict_last_admin_demotion(http_client: Client) -> None:
    """Tests that the last admin of an org cannot be demoted."""
    with dev_login(http_client, "admin"):
        # Create an org. By default the creator is an admin of the org
        resp = http_client.post("/api/core/org", json={"name": "test123"})
        assert resp.json() is not None
        assert 200 <= resp.status_code <= 300
        org_id = resp.json()["id"]

        resp = http_client.put(f"/api/core/org/{org_id}/member/DEV_TEST")
        assert resp.status_code == 204

        resp = http_client.patch(f"/api/core/org/{org_id}/member/DEV_TEST", json={"role": "admin"})
        assert resp.status_code == 204

        resp = http_client.request("DELETE", f"/api/core/org/{org_id}/member/DEV_TEST")
        assert resp.status_code == 204

        # Attempt to demote the last admin
        resp = http_client.patch(f"/api/core/org/{org_id}/member/DEV_ADMIN", json={"role": "member"})
        assert resp.status_code == 400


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
        assert resp.json() is not None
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
        assert resp.json() is not None
        org_id = resp.json()["id"]

        resp = http_client.post("/api/core/org", json={"name": "test345"})
        assert resp.json() is not None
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
        assert resp.json() is not None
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
        assert resp.json() is not None
        token = resp.json()["access_token"]
        invalid_token = "9b598e36-839c-4f94-8a72-38892b0d74dc"
        # invalid_org_id already set above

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
        assert resp.json() is not None
        assert resp.status_code == 201
        link_id = resp.json()["id"]
        # get link by id endpoint
        resp = http_client.get(
            f"/api/v1/links/{org_id}/{link_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.json() is not None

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
        assert resp.json() is not None
        assert resp.status_code == 201
        tp_link_id = resp.json()["id"]

        # get tracking pixel by id endpoint
        resp = http_client.get(
            f"/api/v1/tracking-pixels/{org_id}/{tp_link_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.json() is not None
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
                ],
            },
        )
        assert resp.json() is not None
        token = resp.json()["access_token"]

        resp = http_client.get("/api/v1/users", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 200

        resp = http_client.post(
            "/api/v1/links",
            json=create_link_payload,
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 201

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

        resp = http_client.get(
            f"/api/v1/links/{link_id}/qrcode",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200


def test_get_valid_access_permissions(http_client: Client) -> None:
    with dev_login(http_client, "admin"):
        resp = http_client.get("/api/core/org/valid-permissions")
        assert resp.json() is not None
        assert_is_response_valid(resp)

        assert isinstance(resp.json()["permissions"], list)


def test_org_get_link_permissions(http_client: Client) -> None:
    with dev_login(http_client, "admin"):
        resp = http_client.post("/api/core/org", json={"name": "testorg12"})
        assert resp.json() is not None
        assert 200 <= resp.status_code <= 300
        org_id = resp.json()["id"]
        resp = http_client.get("/api/core/org/random/links")
        assert resp.status_code == 404

        resp = http_client.get("/api/core/org/689540400d104ea00674e39a/links")
        assert resp.status_code == 404

        resp = http_client.get(f"/api/core/org/{org_id}/links")
        assert resp.status_code == 200
    with dev_login(http_client, "user"):
        resp = http_client.get(f"/api/core/org/{org_id}/links")
        assert resp.status_code == 403


def test_org_get_overall_stats_no_links(http_client: Client) -> None:
    """Tests that the overall stats endpoint returns 0s when there are no links."""
    with dev_login(http_client, "admin"):
        resp = http_client.post("/api/core/org", json={"name": "testorg12"})
        assert resp.json() is not None
        assert 200 <= resp.status_code <= 300
        org_id = resp.json()["id"]

        resp = http_client.get(f"/api/core/org/{org_id}/stats")
        assert resp.json() is not None
        assert resp.status_code == 200
        assert resp.json()["total_links"] == 0
        assert resp.json()["total_visits"] == 0
        assert resp.json()["unique_visits"] == 0


@pytest.mark.parametrize(
    ("guest_netid", "expected_status_code"),
    [
        ("DEV_GUEST", 204),
        ("hello", 400),
    ],
)
def test_add_guest_user_to_org(http_client: Client, guest_netid: str, expected_status_code: int) -> None:
    """Tests adding a guest user to an organization."""

    with dev_login(http_client, "admin"):
        resp = http_client.post("/api/core/org", json={"name": "Test Org"})
        assert resp.json() is not None
        org_id = resp.json()["id"]

        resp = http_client.put(f"/api/core/org/{org_id}/guest/{guest_netid}")
        assert resp.status_code == expected_status_code


def test_add_guest_to_multiple_org(http_client: Client) -> None:
    with dev_login(http_client, "admin"):
        resp = http_client.post("/api/core/org", json={"name": "Test Org"})
        assert resp.json() is not None
        org_id = resp.json()["id"]

        resp = http_client.put(f"/api/core/org/{org_id}/guest/DEV_GUEST")
        assert resp.status_code == 204

        resp = http_client.post("/api/core/org", json={"name": "Test Org 2"})
        assert resp.json() is not None
        org_id = resp.json()["id"]
        resp = http_client.put(f"/api/core/org/{org_id}/guest/DEV_GUEST")
        assert resp.status_code == 400


def delete_guest_user_from_org(http_client: Client) -> None:
    """Tests deleting a guest user from an organization."""

    org_id = setup_guest_user(http_client)
    with dev_login(http_client, "admin"):
        resp = http_client.request("DELETE", f"/api/core/org/{org_id}/guest/DEV_GUEST")
        assert resp.status_code == 204
        resp = http_client.get(f"/api/core/org/{org_id}")
        assert resp.json() is not None
        assert resp.status_code == 200
        assert "DEV_GUEST" not in [guest["netid"] for guest in resp.json()["guests"]]

        resp = http_client.get("/api/core/user/DEV_GUEST")
        assert resp.json() is not None
        assert resp.status_code == 200
        assert len(resp.json()["roles"]) == 0


def re_add_user_to_org(http_client: Client) -> None:
    """Tests that a guest user can be re-added to an org after being deleted from it."""

    org_id = setup_guest_user(http_client)
    with dev_login(http_client, "admin"):
        resp = http_client.request("DELETE", f"/api/core/org/{org_id}/guest/DEV_GUEST")
        assert resp.status_code == 204

        resp = http_client.put(f"/api/core/org/{org_id}/guest/DEV_GUEST")
        assert resp.status_code == 204

        resp = http_client.get("/api/core/user/DEV_GUEST")
        assert resp.json() is not None
        assert resp.status_code == 200
        assert any(role["role"] == "guest" for role in resp.json()["roles"])
