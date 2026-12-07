from typing import Any, List

import pytest
from bson.objectid import ObjectId
from fastapi.testclient import TestClient

from tests.util import assert_is_response_valid, dev_login
from tests.helpers import seed_link, seed_organization


def test_get_user_accessible_links_returns_owned_shared_and_org_links(client: TestClient, db: Any) -> None:
    with dev_login(client, "admin"):
        resp = client.post("/api/core/org", json={"name": "facstaff-org"})
        org_id = resp.json()["id"]
        resp = client.put(f"/api/core/org/{org_id}/member/DEV_FACSTAFF")
        assert resp.status_code == 204

        resp = client.post(
            "/api/core/org/access_token",
            json={
                "title": "title",
                "description": "description",
                "permissions": ["read:links", "create:links"],
            },
        )
        token = resp.json()["access_token"]

        owned_link_id = str(
            seed_link(
                db,
                "owned by facstaff",
                "https://example.com/owned-by-facstaff",
                None,
                None,
                {"_id": "DEV_FACSTAFF", "type": "netid"},
                "127.0.0.1",
            )[0]
        )

        org_owned_link_id = str(
            seed_link(
                db,
                "owned by facstaff org",
                "https://example.com/owned-by-org",
                None,
                None,
                {"_id": ObjectId(org_id), "type": "org"},
                "127.0.0.1",
            )[0]
        )

        direct_shared_id = seed_link(
            db,
            "direct viewer shared",
            "https://example.com/direct-viewer",
            None,
            None,
            {"_id": "DEV_ADMIN", "type": "netid"},
            "127.0.0.1",
            viewers=[{"_id": "DEV_FACSTAFF", "type": "netid"}],
        )[0]

        org_shared_id = seed_link(
            db,
            "org editor shared",
            "https://example.com/org-editor",
            None,
            None,
            {"_id": "DEV_ADMIN", "type": "netid"},
            "127.0.0.1",
            editors=[{"_id": org_id, "type": "org"}],
        )[0]

        unrelated_id = seed_link(
            db,
            "unrelated",
            "https://example.com/unrelated",
            None,
            None,
            {"_id": "DEV_ADMIN", "type": "netid"},
            "127.0.0.1",
        )[0]

        resp = client.get(
            "/api/v1/users/DEV_FACSTAFF/links",
            headers={"Authorization": f"Bearer {token}"},
        )

        assert resp.status_code == 200
        returned_ids = {link["_id"] for link in resp.json()["links"]}
        assert owned_link_id in returned_ids
        assert org_owned_link_id in returned_ids
        assert str(direct_shared_id) in returned_ids
        assert str(org_shared_id) in returned_ids
        assert str(unrelated_id) not in returned_ids


def test_get_user_accessible_links_excludes_tracking_pixels_and_deleted_links(client: TestClient, db: Any) -> None:
    with dev_login(client, "admin"):
        resp = client.post(
            "/api/core/org/access_token",
            json={
                "title": "title",
                "description": "description",
                "permissions": ["read:links"],
            },
        )
        token = resp.json()["access_token"]

        visible_link_id = seed_link(
            db,
            "visible link",
            "https://example.com/visible",
            None,
            None,
            {"_id": "DEV_FACSTAFF", "type": "netid"},
            "127.0.0.1",
        )[0]

        tracking_pixel_id = seed_link(
            db,
            "tracking pixel",
            "https://example.com/tracking",
            None,
            None,
            {"_id": "DEV_FACSTAFF", "type": "netid"},
            "127.0.0.1",
            is_tracking_pixel_link=True,
        )[0]

        deleted_link_id = seed_link(
            db,
            "deleted link",
            "https://example.com/deleted",
            None,
            None,
            {"_id": "DEV_FACSTAFF", "type": "netid"},
            "127.0.0.1",
        )[0]
        db.db.urls.update_one({"_id": deleted_link_id}, {"$set": {"deleted": True}})

        legacy_link_id = db.db.urls.insert_one(
            {
                "title": "legacy link",
                "alias": "legacy-link",
                "long_url": "https://example.com/legacy",
                "timeCreated": None,
                "visits": 0,
                "unique_visits": 0,
                "deleted": False,
                "creator_ip": "127.0.0.1",
                "expiration_time": None,
                "owner": {"_id": "DEV_FACSTAFF", "type": "netid"},
                "domain": "",
                "viewers": [],
                "editors": [],
            }
        ).inserted_id

        resp = client.get(
            "/api/v1/users/DEV_FACSTAFF/links",
            headers={"Authorization": f"Bearer {token}"},
        )

        assert resp.status_code == 200
        returned_ids = {link["_id"] for link in resp.json()["links"]}
        assert str(visible_link_id) in returned_ids
        assert str(legacy_link_id) in returned_ids
        assert str(tracking_pixel_id) not in returned_ids
        assert str(deleted_link_id) not in returned_ids


# ---------------------------------------------------------------------------
# PATCH /api/v1/links/<link_id>  (update link)
# ---------------------------------------------------------------------------


def test_update_link_soft_deletes(client: TestClient, db: Any) -> None:
    with dev_login(client, "admin"):
        resp = client.post(
            "/api/core/org/access_token",
            json={
                "title": "title",
                "description": "description",
                "permissions": ["update:links"],
            },
        )
        token = resp.json()["access_token"]

        link_id = str(
            seed_link(
                db,
                "to be deleted",
                "https://example.com/to-delete",
                None,
                None,
                {"_id": "DEV_ADMIN", "type": "netid"},
                "127.0.0.1",
            )[0]
        )

        resp = client.patch(
            f"/api/v1/links/{link_id}",
            json={"deleted": True},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "updated"

        link = db.db.urls.find_one({"_id": ObjectId(link_id)})
        assert link["deleted"] is True

        # second delete on already-deleted link returns 404
        resp = client.patch(
            f"/api/v1/links/{link_id}",
            json={"deleted": True},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 404


def test_update_link_requires_supertoken(client: TestClient, db: Any) -> None:
    with dev_login(client, "admin"):
        resp = client.post("/api/core/org", json={"name": "patch-link-org-test"})
        org_id = resp.json()["id"]

        resp = client.post(
            "/api/core/org/access_token",
            json={
                "title": "title",
                "description": "description",
                "permissions": ["update:links"],
                "organizationId": org_id,
            },
        )
        org_token = resp.json()["access_token"]

        link_id = str(
            seed_link(
                db,
                "test link",
                "https://example.com/patch-test",
                None,
                None,
                {"_id": "DEV_ADMIN", "type": "netid"},
                "127.0.0.1",
            )[0]
        )

        resp = client.patch(
            f"/api/v1/links/{link_id}",
            json={"deleted": False},
            headers={"Authorization": f"Bearer {org_token}"},
        )
        assert resp.status_code == 403
        assert resp.json()["error"]["code"] == "INSUFFICIENT_PERMISSIONS"


def test_update_link_restore_soft_deleted(client: TestClient, db: Any) -> None:
    with dev_login(client, "admin"):
        resp = client.post(
            "/api/core/org/access_token",
            json={
                "title": "title",
                "description": "description",
                "permissions": ["update:links", "read:links"],
            },
        )
        token = resp.json()["access_token"]

        link_id = str(
            seed_link(
                db,
                "restorable link",
                "https://example.com/restore-me",
                None,
                None,
                {"_id": "DEV_ADMIN", "type": "netid"},
                "127.0.0.1",
            )[0]
        )

        # soft-delete via PATCH
        resp = client.patch(
            f"/api/v1/links/{link_id}",
            json={"deleted": True},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200

        # confirm deleted
        link = db.db.urls.find_one({"_id": ObjectId(link_id)})
        assert link["deleted"] is True

        # restore via PATCH
        resp = client.patch(
            f"/api/v1/links/{link_id}",
            json={"deleted": False},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "updated"

        link = db.db.urls.find_one({"_id": ObjectId(link_id)})
        assert link["deleted"] is False
        assert link.get("deleted_by") is None
        assert link.get("deleted_time") is None


def test_update_link_update_expiration_time(client: TestClient, db: Any) -> None:
    with dev_login(client, "admin"):
        resp = client.post(
            "/api/core/org/access_token",
            json={
                "title": "title",
                "description": "description",
                "permissions": ["update:links"],
            },
        )
        token = resp.json()["access_token"]

        link_id = str(
            seed_link(
                db,
                "expiry link",
                "https://example.com/expiry",
                None,
                None,
                {"_id": "DEV_ADMIN", "type": "netid"},
                "127.0.0.1",
            )[0]
        )

        resp = client.patch(
            f"/api/v1/links/{link_id}",
            json={"expiration_time": "2099-01-01T00:00:00Z"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200

        link = db.db.urls.find_one({"_id": ObjectId(link_id)})
        assert link["expiration_time"] is not None

        # remove expiration
        resp = client.patch(
            f"/api/v1/links/{link_id}",
            json={"expiration_time": None},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200

        link = db.db.urls.find_one({"_id": ObjectId(link_id)})
        assert link.get("expiration_time") is None


def test_update_link_rejects_unknown_fields(client: TestClient, db: Any) -> None:
    with dev_login(client, "admin"):
        resp = client.post(
            "/api/core/org/access_token",
            json={
                "title": "title",
                "description": "description",
                "permissions": ["update:links"],
            },
        )
        token = resp.json()["access_token"]

        link_id = str(
            seed_link(
                db,
                "test link",
                "https://example.com/unknown-fields",
                None,
                None,
                {"_id": "DEV_ADMIN", "type": "netid"},
                "127.0.0.1",
            )[0]
        )

        resp = client.patch(
            f"/api/v1/links/{link_id}",
            json={"long_url": "https://evil.com"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# who- org filtering in GET /api/v1/organizations
# ---------------------------------------------------------------------------


def test_get_organizations_excludes_who_orgs(client: TestClient, db: Any) -> None:
    with dev_login(client, "admin"):
        resp = client.post(
            "/api/core/org/access_token",
            json={
                "title": "title",
                "description": "description",
                "permissions": ["read:organizations", "create:organizations"],
            },
        )
        token = resp.json()["access_token"]

        # Create a normal org and a who- org directly in DB
        seed_organization(db, "normal-org-visible")
        seed_organization(db, "who-netid123")

        resp = client.get(
            "/api/v1/organizations",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200
        names = [o["name"] for o in resp.json()["organizations"]]
        assert "normal-org-visible" in names
        assert "who-netid123" not in names


# ---------------------------------------------------------------------------
# who- link filtering in GET /api/v1/users/<netid>/links
# ---------------------------------------------------------------------------


def test_get_user_accessible_links_excludes_who_links(client: TestClient, db: Any) -> None:
    with dev_login(client, "admin"):
        resp = client.post(
            "/api/core/org/access_token",
            json={
                "title": "title",
                "description": "description",
                "permissions": ["read:links"],
            },
        )
        token = resp.json()["access_token"]

        normal_link_id = str(
            seed_link(
                db,
                "normal link",
                "https://example.com/normal",
                None,
                None,
                {"_id": "DEV_FACSTAFF", "type": "netid"},
                "127.0.0.1",
            )[0]
        )

        who_link_id = db.db.urls.insert_one(
            {
                "title": "who link",
                "alias": "who-abc123",
                "long_url": "https://example.com/who",
                "timeCreated": None,
                "visits": 0,
                "unique_visits": 0,
                "deleted": False,
                "creator_ip": "127.0.0.1",
                "expiration_time": None,
                "owner": {"_id": "DEV_FACSTAFF", "type": "netid"},
                "domain": "",
                "viewers": [],
                "editors": [],
            }
        ).inserted_id

        resp = client.get(
            "/api/v1/users/DEV_FACSTAFF/links",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200
        returned_ids = {link["_id"] for link in resp.json()["links"]}
        assert normal_link_id in returned_ids
        assert str(who_link_id) not in returned_ids


# ---------------------------------------------------------------------------
# Session API who- link guards (link.py)
# ---------------------------------------------------------------------------


def test_session_patch_who_link_blocked_for_non_admin(client: TestClient, db: Any) -> None:
    with dev_login(client, "facstaff"):
        who_link_id = db.db.urls.insert_one(
            {
                "title": "who link",
                "alias": "who-session-patch",
                "long_url": "https://example.com/original",
                "timeCreated": None,
                "visits": 0,
                "unique_visits": 0,
                "deleted": False,
                "creator_ip": "127.0.0.1",
                "expiration_time": None,
                "owner": {"_id": "DEV_FACSTAFF", "type": "netid"},
                "domain": "",
                "viewers": [],
                "editors": [],
            }
        ).inserted_id

        resp = client.patch(
            f"/api/core/link/{who_link_id}",
            json={"title": "hacked"},
        )
        assert resp.status_code == 403


def test_session_delete_who_link_blocked_for_non_admin(client: TestClient, db: Any) -> None:
    with dev_login(client, "facstaff"):
        who_link_id = db.db.urls.insert_one(
            {
                "title": "who link",
                "alias": "who-session-delete",
                "long_url": "https://example.com/original",
                "timeCreated": None,
                "visits": 0,
                "unique_visits": 0,
                "deleted": False,
                "creator_ip": "127.0.0.1",
                "expiration_time": None,
                "owner": {"_id": "DEV_FACSTAFF", "type": "netid"},
                "domain": "",
                "viewers": [],
                "editors": [],
            }
        ).inserted_id

        resp = client.delete(f"/api/core/link/{who_link_id}")
        assert resp.status_code == 403


def test_org_search_excludes_who_orgs(client: TestClient, db: Any) -> None:
    with dev_login(client, "admin"):
        seed_organization(db, "who-test-personal")
        seed_organization(db, "visible-org")

        resp = client.post(
            "/api/core/search/org",
            json={
                "query": "",
                "show_all": True,
                "filter_deleted": False,
                "sort": {"key": "name", "order": "ascending"},
                "pagination": {"skip": 0, "limit": 50},
            },
        )
        assert resp.status_code == 200
        names = [o["name"] for o in resp.json()["results"]]
        assert "visible-org" in names
        assert "who-test-personal" not in names


def test_update_link_invalid_expiration_returns_400(client: TestClient, db: Any) -> None:
    with dev_login(client, "admin"):
        resp = client.post(
            "/api/core/org/access_token",
            json={
                "title": "title",
                "description": "description",
                "permissions": ["update:links"],
            },
        )
        token = resp.json()["access_token"]

        link_id = str(
            seed_link(
                db,
                "expiry test",
                "https://example.com/expiry",
                None,
                None,
                {"_id": "DEV_ADMIN", "type": "netid"},
                "127.0.0.1",
            )[0]
        )

        resp = client.patch(
            f"/api/v1/links/{link_id}",
            json={"expiration_time": "not-a-valid-date"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "INVALID_EXPIRATION_TIME"


def test_session_patch_who_link_allowed_for_admin(client: TestClient, db: Any) -> None:
    with dev_login(client, "admin"):
        who_link_id = db.db.urls.insert_one(
            {
                "title": "who link",
                "alias": "who-admin-patch",
                "long_url": "https://example.com/original",
                "timeCreated": None,
                "visits": 0,
                "unique_visits": 0,
                "deleted": False,
                "creator_ip": "127.0.0.1",
                "expiration_time": None,
                "owner": {"_id": "DEV_ADMIN", "type": "netid"},
                "domain": "",
                "viewers": [],
                "editors": [],
            }
        ).inserted_id

        resp = client.patch(
            f"/api/core/link/{who_link_id}",
            json={"title": "admin updated"},
        )
        assert resp.status_code == 204
